# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The journeys of a person through the to-do page and through the shell, in a
real Chromium, against the Keycloak of ``identity-provider/``.

Keycloak runs in Docker, with the image and the realm of the compose file. Each
application runs on uvicorn at its real address, to-do at
``http://localhost:8010`` and notes at ``http://localhost:8020``, with its own
``oneberth.toml`` and ``roles.toml``, the secrets of ``demo.env`` and a store in
a temporary directory. The shell runs at ``http://localhost:8000``, on
``composed/shell.toml``.

On the to-do page alone, Grace signs in at Keycloak's own page, adds an item
and signs out. In the shell, she signs in to each application from a new
window, and moves between them on the rail. She makes a note a to-do, and
notes calls to-do for her, over the network.

The tests are marked ``docker``. They skip without a Docker daemon or without a
Chromium. ``ONEBERTH_TEST_CHROMIUM`` names a Chromium to use when Playwright's
own build is not installed.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn

from notes._store import NotesStore
from notes.app import HERE as NOTES
from notes.app import create_app as create_notes
from oneberth_access import Access, read_config
from oneberth_access.shell import create_shell, load_shell_config
from todo._store import TodoStore
from todo.app import HERE as TODO
from todo.app import create_app as create_todo

pytestmark = pytest.mark.docker

EXAMPLES = Path(__file__).parents[1]
COMPOSE = EXAMPLES / "identity-provider" / "compose.yaml"
REALM = EXAMPLES / "identity-provider" / "realm.json"
DEMO_ENV = EXAMPLES / "demo.env"
SHELL_TOML = EXAMPLES / "composed" / "shell.toml"
SHELL = "http://localhost:8000"
CHROMIUM_ENV = "ONEBERTH_TEST_CHROMIUM"
START_SECONDS = 180
TIMEOUT_MS = 15_000


def docker_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=20, check=True)
    except (subprocess.SubprocessError, OSError):
        return False
    return True


def demo_env() -> dict[str, str]:
    """The secrets of ``demo.env``: one ``NAME=value`` a line."""
    lines = DEMO_ENV.read_text().splitlines()
    pairs = (line.split("=", 1) for line in lines if line and not line.startswith("#"))
    return {name: value for name, value in pairs}


@pytest.fixture(scope="module")
def keycloak() -> Iterator[str]:
    """The Keycloak of the compose file, on a free port; the issuer of its realm."""
    if not docker_running():
        pytest.skip("no Docker daemon: this journey starts Keycloak")
    image = re.search(r"^\s*image:\s*(\S+)", COMPOSE.read_text(), re.MULTILINE)
    assert image is not None, f"{COMPOSE} names no image"
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    name = f"oneberth-examples-keycloak-{port}"
    subprocess.run(
        ["docker", "run", "--detach", "--rm", "--name", name,
         "--publish", f"127.0.0.1:{port}:8080",
         "--volume", f"{REALM}:/opt/keycloak/data/import/realm.json:ro",
         image.group(1), "start-dev", "--import-realm"],
        check=True, capture_output=True, timeout=600,
    )  # fmt: skip
    issuer = f"http://localhost:{port}/realms/examples"
    try:
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                metadata = f"{issuer}/.well-known/openid-configuration"
                httpx2.get(metadata).raise_for_status()
                break
            except httpx2.HTTPError:
                if time.monotonic() > deadline:
                    logs = subprocess.run(
                        ["docker", "logs", "--tail", "30", name],
                        capture_output=True, text=True, timeout=30,
                    )  # fmt: skip
                    raise AssertionError(
                        f"Keycloak did not start: {logs.stdout}"
                    ) from None
                time.sleep(1)
        yield issuer
    finally:
        subprocess.run(
            ["docker", "rm", "--force", name], capture_output=True, timeout=60
        )


def access_of(folder: Path, issuer: str) -> Access:
    """The ``Access`` of an example's own ``oneberth.toml``, on this issuer."""
    with (folder / "oneberth.toml").open("rb") as handle:
        table = tomllib.load(handle)
    table["identity_provider"]["issuer"] = issuer
    return Access(read_config(table, base=folder, environ=demo_env()))


@contextmanager
def served(app: Any, public_url: str) -> Iterator[str]:
    """``app`` on uvicorn, in a thread, at the port of ``public_url``."""
    port = int(public_url.rsplit(":", 1)[1])
    sock = socket.create_server(("127.0.0.1", port))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert thread.is_alive(), f"{public_url} did not start"
            assert time.monotonic() < deadline, f"{public_url} did not start"
            time.sleep(0.02)
        yield public_url
    finally:
        server.should_exit = True
        thread.join()
        sock.close()


@pytest.fixture
def todo(keycloak: str, tmp_path: Path) -> Iterator[str]:
    """The to-do application at its real address; that address."""
    access = access_of(TODO, keycloak)
    app = create_todo(access, TodoStore(tmp_path / "todo.db"))
    with served(app, access.config.public_url) as address:
        yield address


@pytest.fixture
def notes(keycloak: str, tmp_path: Path) -> Iterator[str]:
    """The notes application at its real address; that address."""
    access = access_of(NOTES, keycloak)
    app = create_notes(access, NotesStore(tmp_path / "notes.db"))
    with served(app, access.config.public_url) as address:
        yield address


@pytest.fixture
def shell() -> Iterator[str]:
    """The shell of ``composed/shell.toml`` at its address; that address."""
    with served(create_shell(load_shell_config(SHELL_TOML)), SHELL) as address:
        yield address


@pytest.fixture(scope="module")
def chromium() -> Iterator[Any]:
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        executable = os.environ.get(CHROMIUM_ENV) or None
        try:
            browser = playwright.chromium.launch(executable_path=executable)
        except sync_api.Error as error:
            pytest.skip(f"no browser: {str(error).splitlines()[0]}; set {CHROMIUM_ENV}")
        yield browser
        browser.close()


@pytest.fixture
def page(chromium: Any) -> Iterator[Any]:
    """A page of a browser with no cookies yet."""
    context = chromium.new_context()
    context.set_default_timeout(TIMEOUT_MS)
    yield context.new_page()
    context.close()


def sign_in_at_keycloak(page: Any, username: str, password: str) -> None:
    """The person fills Keycloak's own form."""
    page.locator("#username").fill(username)
    page.locator("#password").fill(password)
    page.locator("#kc-login").click()


def test_grace_signs_in_adds_an_item_and_signs_out(page: Any, todo: str) -> None:
    from playwright.sync_api import expect

    # The sign-in returns to the whole address of the page: its path, its
    # query and its hash.
    here = f"{todo}/?list=mine#/later"
    page.goto(here)
    page.get_by_role("button", name="Sign in").click()

    sign_in_at_keycloak(page, "grace", "grace")

    expect(page.get_by_role("heading", name="My to-do list")).to_be_visible()
    assert page.url == here
    expect(page.get_by_text("Grace Hopper")).to_be_visible()
    expect(page.get_by_text("Nothing to do.")).to_be_visible()
    page.get_by_placeholder("What is there to do?").fill("write the compiler")
    page.get_by_role("button", name="Add").click()
    expect(page.locator("li", has_text="write the compiler")).to_be_visible()
    expect(page.get_by_role("heading", name="As a manager")).to_have_count(0)

    page.get_by_role("button", name="Sign out").click()

    expect(page.get_by_role("button", name="Sign in")).to_be_visible()


def closed(window: Any) -> None:
    """The new window of a sign-in closes by itself."""
    if not window.is_closed():
        window.wait_for_event("close")


def test_grace_moves_between_the_applications_of_the_shell(
    page: Any, todo: str, notes: str, shell: str
) -> None:
    from playwright.sync_api import expect

    page.goto(f"{shell}/")

    rail = page.get_by_role("navigation", name="Applications")
    to_do_icon = rail.get_by_role("link", name="To-do")
    notes_icon = rail.get_by_role("link", name="Notes")
    expect(to_do_icon).to_have_attribute("aria-current", "page")
    expect(notes_icon).not_to_have_attribute("aria-current", "page")
    expect(to_do_icon.locator("img")).to_have_attribute("src", f"{todo}/auth/icon")
    expect(notes_icon.locator("img")).to_have_attribute("src", f"{notes}/auth/icon")
    page.wait_for_function(
        "[...document.querySelectorAll('#rail img')]"
        ".every((icon) => icon.complete && icon.naturalWidth > 0)"
    )
    to_do = page.frame_locator('iframe[title="To-do"]')
    expect(to_do.get_by_role("button", name="Sign in")).to_be_visible()

    # To-do: the frame opens a new window, and Grace fills Keycloak's form.
    with page.context.expect_page() as opened:
        to_do.get_by_role("button", name="Sign in").click()
    window = opened.value
    sign_in_at_keycloak(window, "grace", "grace")
    closed(window)

    expect(to_do.get_by_role("heading", name="My to-do list")).to_be_visible()
    expect(to_do.get_by_text("Grace Hopper")).to_be_visible()
    to_do.get_by_placeholder("What is there to do?").fill("write the compiler")
    to_do.get_by_role("button", name="Add").click()
    expect(to_do.locator("li", has_text="write the compiler")).to_be_visible()
    assert page.url == f"{shell}/"

    # Notes: Keycloak knows Grace already, and the new window just closes.
    notes_icon.click()

    expect(page).to_have_url(f"{shell}/notes")
    expect(notes_icon).to_have_attribute("aria-current", "page")
    expect(page.locator('iframe[title="To-do"]')).to_be_hidden()
    notes_frame = page.frame_locator('iframe[title="Notes"]')
    with page.context.expect_page() as opened:
        notes_frame.get_by_role("button", name="Sign in").click()
    closed(opened.value)
    expect(notes_frame.get_by_role("heading", name="My notes")).to_be_visible()
    notes_frame.get_by_placeholder("Write a note").fill("a bug is a moth")
    notes_frame.get_by_role("button", name="Add").click()
    note = notes_frame.locator("li", has_text="a bug is a moth")
    expect(note).to_be_visible()

    # Notes calls to-do for Grace, and the note becomes an item of hers.
    note.get_by_role("button", name="Make it a to-do").click()
    expect(note.get_by_role("button", name="In the to-do list")).to_be_disabled()

    # Back to to-do: the same frame, and its list loads again in view.
    to_do_icon.click()

    expect(page).to_have_url(f"{shell}/to-do")
    expect(to_do.locator("li", has_text="write the compiler")).to_be_visible()
    expect(to_do.locator("li", has_text="a bug is a moth")).to_be_visible()
    expect(page.locator('iframe[title="Notes"]')).to_be_hidden()
    expect(page.locator("iframe")).to_have_count(2)

    # The back button returns to notes, and a path opens its application.
    page.go_back()

    expect(page).to_have_url(f"{shell}/notes")
    expect(notes_frame.locator("li", has_text="a bug is a moth")).to_be_visible()
    page.goto(f"{shell}/notes")
    expect(notes_icon).to_have_attribute("aria-current", "page")
    expect(notes_frame.get_by_role("heading", name="My notes")).to_be_visible()
