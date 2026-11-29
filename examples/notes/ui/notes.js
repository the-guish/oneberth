// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The notes application's interface: my notes, and a manager's pick of a user.

import { call, el, managerSection } from "./lib.js";

export const title = "Notes";

export async function mount(root, session) {
  const list = el("ul", { className: "rows" });
  const content = el("textarea", { required: true, rows: 3, maxLength: 10000, placeholder: "Write a note" });
  const form = el("form", {}, content, el("button", {}, "Add"));
  root.append(el("h1", {}, "My notes"), form, list);

  let manager = null;
  if (session.roles.includes("notes/manager")) {
    manager = managerSection({
      users: () => call("GET", "/notes/users"),
      rowsOf: (user) => call("GET", `/notes/users/${user}/notes`),
      row: (note) => el("li", {}, el("span", { className: "text" }, note.content)),
      nothing: "No notes.",
    });
    root.append(manager.section);
  }

  async function refresh() {
    const notes = await call("GET", "/notes/notes");
    list.replaceChildren(...notes.map(row));
    if (notes.length === 0) list.append(el("li", { className: "empty" }, "No notes."));
    await manager?.refresh();
  }

  function row(note) {
    const remove = el("button", { type: "button", ariaLabel: "Delete this note" }, "Delete");
    remove.addEventListener("click", async () => {
      await call("DELETE", `/notes/notes/${note.id}`);
      await refresh();
    });
    return el("li", {}, el("span", { className: "text" }, note.content), remove);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Emptied before the answer, so that what is typed meanwhile stays.
    const written = content.value;
    content.value = "";
    await call("POST", "/notes/notes", { content: written });
    await refresh();
  });

  await refresh();
}
