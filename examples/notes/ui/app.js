// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page of the notes application: my notes, and a manager's pick of a user.
//
// `/auth/oneberth.js` is oneberth's. `session` says who is signed in and what
// they may do. `signIn` signs a person in: from a new window when the page is
// in the shell's frame, and in this window when the application stands alone.

import { session, signIn, signOut } from "/auth/oneberth.js";

const root = document.getElementById("root");

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// A write is JSON.
async function call(method, path, body) {
  const init = { method, headers: { accept: "application/json" } };
  if (body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  if (response.status === 401) location.reload();
  if (!response.ok) throw new Error(`The server answered ${response.status}`);
  return response.status === 204 ? undefined : response.json();
}

function button(text, onClick) {
  const node = el("button", { type: "button" }, text);
  node.addEventListener("click", onClick);
  return node;
}

const { principal } = await session();
if (principal === null) {
  root.append(el("h1", {}, "Notes"), button("Sign in", signIn));
} else {
  root.append(el("header", {}, el("h1", {}, "My notes"), el("span", {}, principal.name), button("Sign out", signOut)));
  await mine();
  if (principal.permissions.includes("all:read")) await manager();
}

async function mine() {
  const list = el("ul", { className: "rows" });
  const content = el("textarea", { required: true, rows: 3, maxLength: 10000, placeholder: "Write a note" });
  const form = el("form", {}, content, el("button", {}, "Add"));
  root.append(form, list);

  async function refresh() {
    const notes = await call("GET", "/api/notes");
    list.replaceChildren(...notes.map(row));
    if (notes.length === 0) list.append(el("li", { className: "empty" }, "No notes."));
  }

  function row(note) {
    const remove = button("Delete", async () => {
      await call("DELETE", `/api/notes/${note.id}`);
      await refresh();
    });
    // The notes application calls the to-do application for this user.
    const toDo = button("Make it a to-do", async () => {
      toDo.disabled = true;
      try {
        await call("POST", `/api/notes/${note.id}/to-do`);
        toDo.textContent = "In the to-do list";
      } catch (error) {
        toDo.disabled = false;
        throw error;
      }
    });
    return el("li", {}, el("span", { className: "text" }, note.content), toDo, remove);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Emptied before the answer, so that what is typed meanwhile stays.
    const written = content.value;
    content.value = "";
    await call("POST", "/api/notes", { content: written });
    await refresh();
  });

  await refresh();
}

async function manager() {
  const pick = el("select", { ariaLabel: "User" });
  const list = el("ul", { className: "rows" });
  root.append(el("section", { className: "manager" }, el("h2", {}, "As a manager"), pick, list));

  const users = await call("GET", "/api/users");
  pick.append(
    el("option", { value: "" }, users.length === 0 ? "Nobody has a note yet" : "Pick a user…"),
    ...users.map((user) => el("option", { value: user.id }, user.name)),
  );
  pick.addEventListener("change", async () => {
    const notes = pick.value === "" ? [] : await call("GET", `/api/users/${encodeURIComponent(pick.value)}/notes`);
    list.replaceChildren(...notes.map((note) => el("li", {}, el("span", { className: "text" }, note.content))));
  });
}
