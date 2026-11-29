// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// What the page and each application's module share: an element builder and
// the request helper. A write is JSON, the one content type a backend accepts.

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

export async function call(method, path, body) {
  const init = { method, headers: { accept: "application/json" } };
  if (method !== "GET" && method !== "DELETE") {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(body ?? {});
  }
  const response = await fetch(path, init);
  if (response.status === 401) location.reload();
  if (!response.ok) {
    const refusal = await response.json().catch(() => ({}));
    throw new Error(refusal.detail ?? `The server answered ${response.status}`);
  }
  return response.status === 204 ? undefined : response.json();
}

// A manager's part of an application: pick a user, read that user's rows.
export function managerSection({ users, rowsOf, row, nothing }) {
  const pick = el("select", { ariaLabel: "User" });
  const rows = el("ul", { className: "rows" });
  const section = el("section", { className: "manager" }, el("h2", {}, "As a manager"), pick, rows);

  async function show() {
    const found = pick.value === "" ? [] : await rowsOf(pick.value);
    rows.replaceChildren(...found.map(row));
    if (pick.value !== "" && found.length === 0) rows.append(el("li", { className: "empty" }, nothing));
  }

  async function refresh() {
    const chosen = pick.value;
    const found = await users();
    pick.replaceChildren(
      el("option", { value: "" }, found.length === 0 ? "Nobody has written anything yet" : "Pick a user…"),
      ...found.map((user) => el("option", { value: user.id }, user.name)),
    );
    if (found.some((user) => user.id === chosen)) pick.value = chosen;
    await show();
  }

  pick.addEventListener("change", show);
  return { section, refresh };
}
