# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The shell: its configuration, its routes and its Content-Security-Policy, in
memory. The page itself runs in the browser journey of the examples."""

from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from oneberth_access import ConfigError
from oneberth_access.shell import (
    ShellConfig,
    create_shell,
    load_shell_config,
    read_shell_config,
)
from oneberth_access.shell.__main__ import main

TODO = "http://localhost:8010"
NOTES = "https://notes.example.com"
PAGE_FILES = ("index.html", "shell.js", "shell.css")


@pytest.fixture
def shell() -> TestClient:
    return TestClient(create_shell(ShellConfig((TODO, NOTES))))


def test_reads_the_applications_in_their_order(tmp_path: Path) -> None:
    (tmp_path / "shell.toml").write_text(
        'applications = ["https://Notes.example.com/", "http://localhost:8010"]\n'
    )

    config = load_shell_config(tmp_path / "shell.toml")

    assert config.applications == (NOTES, TODO)


@pytest.mark.parametrize(
    ("table", "why"),
    [
        ({"applications": [TODO], "public_url": TODO}, "unknown keys public_url"),
        ({}, "applications is a list"),
        ({"applications": TODO}, "applications is a list"),
        ({"applications": []}, "applications is a list"),
        ({"applications": [7]}, "is no string"),
        ({"applications": ["http://notes.example.com"]}, "the address"),
        ({"applications": ["https://notes.example.com/app"]}, "the address"),
        ({"applications": ["notes.example.com"]}, "the address"),
        ({"applications": [NOTES, NOTES + "/"]}, "comes twice"),
    ],
)
def test_refuses_a_configuration_that_cannot_serve(
    table: dict[str, Any], why: str
) -> None:
    with pytest.raises(ConfigError, match=why):
        read_shell_config(table)


def test_refuses_a_file_it_cannot_read(tmp_path: Path) -> None:
    (tmp_path / "broken.toml").write_text("applications = [")

    with pytest.raises(ConfigError, match=r"missing\.toml"):
        load_shell_config(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match=r"broken\.toml"):
        load_shell_config(tmp_path / "broken.toml")


def test_lists_the_applications(shell: TestClient) -> None:
    answer = shell.get("/_shell/applications")

    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/json"
    assert answer.json() == {"applications": [TODO, NOTES]}


@pytest.mark.parametrize(
    ("path", "content_type"),
    [
        ("/_shell/shell.js", "text/javascript; charset=utf-8"),
        ("/_shell/shell.css", "text/css; charset=utf-8"),
    ],
)
def test_serves_the_files_of_its_page(
    shell: TestClient, path: str, content_type: str
) -> None:
    answer = shell.get(path)

    assert answer.status_code == 200
    assert answer.headers["content-type"] == content_type


@pytest.mark.parametrize("path", ["/", "/to-do", "/notes", "/a/b?c=d"])
def test_answers_the_page_for_any_path(shell: TestClient, path: str) -> None:
    answer = shell.get(path)

    assert answer.status_code == 200
    assert answer.headers["content-type"] == "text/html; charset=utf-8"
    assert '<nav id="rail" aria-label="Applications">' in answer.text


def test_an_unknown_file_of_the_shell_is_not_found(shell: TestClient) -> None:
    assert shell.get("/_shell/missing.js").status_code == 404


def test_the_page_loads_its_script_and_style_from_files(shell: TestClient) -> None:
    page = shell.get("/").text

    scripts = re.findall(r"<script([^>]*)>(.*?)</script>", page, re.DOTALL)
    assert scripts == [(' type="module" src="/_shell/shell.js"', "")]
    assert "<style" not in page
    assert ' style="' not in page
    assert '<link rel="stylesheet" href="/_shell/shell.css" />' in page


@pytest.mark.parametrize("path", ["/", "/_shell/applications", "/_shell/missing"])
def test_every_answer_frames_and_reaches_the_applications_alone(
    shell: TestClient, path: str
) -> None:
    policy = shell.get(path).headers["content-security-policy"]

    directives = dict(part.split(" ", 1) for part in policy.split("; "))
    assert directives == {
        "default-src": "'none'",
        "script-src": "'self'",
        "style-src": "'self'",
        "connect-src": f"'self' {TODO} {NOTES}",
        "img-src": f"{TODO} {NOTES}",
        "frame-src": f"{TODO} {NOTES}",
        "base-uri": "'none'",
        "form-action": "'none'",
        "frame-ancestors": "'none'",
    }


def test_keeps_no_cookie(shell: TestClient) -> None:
    for path in ("/", "/_shell/applications", "/_shell/shell.js"):
        assert "set-cookie" not in shell.get(path).headers


def test_the_page_files_ship_in_the_package() -> None:
    page = files("oneberth_access.shell") / "page"

    for name in PAGE_FILES:
        assert "SPDX-License-Identifier: Apache-2.0" in (page / name).read_text()


def test_the_command_serves_the_file_on_localhost_8000(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    served: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: served.update(options))
    (tmp_path / "shell.toml").write_text(f'applications = ["{TODO}"]\n')

    main([str(tmp_path / "shell.toml")])
    assert served == {"host": "localhost", "port": 8000}
    main([str(tmp_path / "shell.toml"), "--host", "127.0.0.1", "--port", "9000"])
    assert served == {"host": "127.0.0.1", "port": 9000}


def test_the_command_stops_on_a_bad_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "shell.toml").write_text('applications = ["notes.example.com"]\n')

    with pytest.raises(SystemExit) as stopped:
        main([str(tmp_path / "shell.toml")])

    assert stopped.value.code == 2
    assert "the address 'notes.example.com'" in capsys.readouterr().err
