// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page: who is signed in, and one tab per application. `apps.json` names
// the applications of this backend, and each is a module that exports `title`
// and `mount(root, session)`.

import { call, el } from "./lib.js";

const root = document.getElementById("root");

function signIn(session) {
  if (session.mode === "local") {
    return el("p", {}, "Nobody is signed in. Start the backend again and open the address it prints.");
  }
  return el(
    "ul",
    {},
    ...session.providers.map((provider) =>
      el("li", {}, el("a", { href: `/auth/login/${provider.id}` }, `Sign in with ${provider.title}`)),
    ),
  );
}

async function main() {
  const session = await call("GET", "/auth/session");
  if (session.principal === null) {
    root.replaceChildren(el("h1", {}, "oneberth example"), signIn(session));
    return;
  }
  const names = await call("GET", "./apps.json");
  const apps = await Promise.all(names.map((name) => import(`./${name}.js`)));
  const area = el("main");
  const tabs = apps.map((app) => el("button", { type: "button" }, app.title));
  const areas = apps.map(() => null);

  function choose(at) {
    tabs.forEach((tab, other) => tab.setAttribute("aria-current", other === at ? "page" : "false"));
    if (areas[at] === null) {
      areas[at] = el("div");
      apps[at].mount(areas[at], session).catch((failure) => {
        areas[at].append(el("p", { className: "failure" }, failure.message));
      });
    }
    area.replaceChildren(areas[at]);
  }

  tabs.forEach((tab, at) => tab.addEventListener("click", () => choose(at)));
  const out = el("button", { type: "button" }, "Sign out");
  out.addEventListener("click", async () => {
    await call("POST", "/auth/logout");
    location.reload();
  });
  root.replaceChildren(
    el(
      "header",
      {},
      el("nav", {}, ...tabs),
      el("span", { className: "who" }, session.principal.name ?? session.principal.email ?? "Someone"),
      el("span", { className: "roles" }, session.roles.join(", ")),
      ...(session.mode === "local" ? [] : [out]),
    ),
    area,
  );
  choose(0);
}

main().catch((failure) => {
  root.replaceChildren(el("p", { className: "failure" }, failure.message));
});
