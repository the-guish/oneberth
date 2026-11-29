// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page of the to-do application: my list, and a manager's pick of a user.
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
  root.append(el("h1", {}, "To-do"), button("Sign in", signIn));
} else {
  root.append(el("header", {}, el("h1", {}, "My to-do list"), el("span", {}, principal.name), button("Sign out", signOut)));
  await mine();
  if (principal.permissions.includes("all:read")) await manager();
}

async function mine() {
  const list = el("ul", { className: "rows" });
  const description = el("input", { required: true, maxLength: 500, placeholder: "What is there to do?" });
  const form = el("form", {}, description, el("button", {}, "Add"));
  root.append(form, list);

  async function refresh() {
    const items = await call("GET", "/api/items");
    list.replaceChildren(...items.map(row));
    if (items.length === 0) list.append(el("li", { className: "empty" }, "Nothing to do."));
  }

  function row(item) {
    const box = el("input", { type: "checkbox", checked: item.done, ariaLabel: `Done: ${item.description}` });
    box.addEventListener("change", async () => {
      await call("PUT", `/api/items/${item.id}/done`, { done: box.checked });
      await refresh();
    });
    const remove = button("Delete", async () => {
      await call("DELETE", `/api/items/${item.id}`);
      await refresh();
    });
    return el("li", { className: item.done ? "done" : "" }, box, el("span", { className: "text" }, item.description), remove);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Emptied before the answer, so that what is typed meanwhile stays.
    const written = description.value;
    description.value = "";
    await call("POST", "/api/items", { description: written });
    await refresh();
  });

  await refresh();

  // The shell hides this frame while another application shows, and that
  // application may add an item meanwhile. The list loads again when the page
  // comes back into view.
  let inView = true;
  new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting && !inView) refresh();
    inView = entry.isIntersecting;
  }).observe(document.documentElement);
}

async function manager() {
  const pick = el("select", { ariaLabel: "User" });
  const list = el("ul", { className: "rows" });
  root.append(el("section", { className: "manager" }, el("h2", {}, "As a manager"), pick, list));

  const users = await call("GET", "/api/users");
  pick.append(
    el("option", { value: "" }, users.length === 0 ? "Nobody has an item yet" : "Pick a user…"),
    ...users.map((user) => el("option", { value: user.id }, user.name)),
  );
  pick.addEventListener("change", async () => {
    const items = pick.value === "" ? [] : await call("GET", `/api/users/${encodeURIComponent(pick.value)}/items`);
    list.replaceChildren(
      ...items.map((item) =>
        el("li", { className: item.done ? "done" : "" }, item.done ? "☑" : "☐", el("span", { className: "text" }, item.description)),
      ),
    );
  });
}
