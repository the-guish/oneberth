// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The to-do application's interface: my list, and a manager's pick of a user.

import { call, el, managerSection } from "./lib.js";

export const title = "To-do";

export async function mount(root, session) {
  const list = el("ul", { className: "rows" });
  const description = el("input", { required: true, maxLength: 500, placeholder: "What is there to do?" });
  const form = el("form", {}, description, el("button", {}, "Add"));
  root.append(el("h1", {}, "My to-do list"), form, list);

  let manager = null;
  if (session.roles.includes("todo/manager")) {
    manager = managerSection({
      users: () => call("GET", "/todo/users"),
      rowsOf: (user) => call("GET", `/todo/users/${user}/items`),
      row: (item) =>
        el(
          "li",
          { className: item.done ? "done" : "" },
          el("span", {}, item.done ? "☑" : "☐"),
          el("span", { className: "text" }, item.description),
        ),
      nothing: "Nothing to do.",
    });
    root.append(manager.section);
  }

  async function refresh() {
    const items = await call("GET", "/todo/items");
    list.replaceChildren(...items.map(row));
    if (items.length === 0) list.append(el("li", { className: "empty" }, "Nothing to do."));
    await manager?.refresh();
  }

  function row(item) {
    const box = el("input", { type: "checkbox", checked: item.done, ariaLabel: `Done: ${item.description}` });
    box.addEventListener("change", async () => {
      await call("PUT", `/todo/items/${item.id}/done`, { done: box.checked });
      await refresh();
    });
    const remove = el("button", { type: "button", ariaLabel: `Delete: ${item.description}` }, "Delete");
    remove.addEventListener("click", async () => {
      await call("DELETE", `/todo/items/${item.id}`);
      await refresh();
    });
    return el(
      "li",
      { className: item.done ? "done" : "" },
      box,
      el("span", { className: "text" }, item.description),
      remove,
    );
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Emptied before the answer, so that what is typed meanwhile stays.
    const written = description.value;
    description.value = "";
    await call("POST", "/todo/items", { description: written });
    await refresh();
  });

  await refresh();
}
