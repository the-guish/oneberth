// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The frame a host draws its applications in: who is signed in, and one tab
// per application. A host's `main.js` imports its applications and gives them
// to `shell`. An application is a module that exports `title` and
// `mount(root, session)`. The shell imports no application.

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

async function draw(apps) {
  const session = await call("GET", "/auth/session");
  if (session.principal === null) {
    root.replaceChildren(el("h1", {}, "oneberth example"), signIn(session));
    return;
  }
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

export function shell(apps) {
  draw(apps).catch((failure) => {
    root.replaceChildren(el("p", { className: "failure" }, failure.message));
  });
}
