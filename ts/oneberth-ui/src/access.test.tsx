// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

/** The shell on `oneberth-access`: its session, no account pages, and `can`. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { getJson } from "./api";
import type { AppProps, ShellApp } from "./apps";
import { can } from "./index";
import {
  loadSession,
  sessionOf,
  sessionSnapshot,
  type AccessAnswer,
  type Permission,
  type Session,
} from "./session";
import { Shell } from "./Shell";
import { serve } from "./test/server";

/** What `oneberth.web` answers. */
const WEB: Session = {
  mode: "providers",
  providers: [{ id: "okta", title: "Okta" }],
  principal: { kind: "user", id: "8d4c", name: "Ada", email: "ada@example.com", provider: "okta" },
  roles: ["neorc/user"],
  pairing: null,
};

/** What `oneberth-access` answers. */
const ACCESS: AccessAnswer = {
  principal: {
    subject: "00u1",
    issuer: "https://idp.example",
    name: "Ada",
    email: "ada@example.com",
    kind: "person",
    roles: ["orders-editors"],
  },
  permissions: [
    { resource: "orders", action: "read" },
    { resource: "orders", action: "write" },
  ],
  providers: [{ id: "okta", title: "Okta", login: "/auth/login/okta" }],
  local: false,
};

function Sample({ session }: Readonly<AppProps>) {
  return (
    <div>
      <p>{can(session, "orders", "read") ? "May read orders" : "May not read orders"}</p>
      <button type="button" onClick={() => void getJson("/orders").catch(() => undefined)}>
        Ask
      </button>
    </div>
  );
}

const APPS: ShellApp[] = [
  { name: "alpha", title: "Alpha", icon: null, load: () => Promise.resolve({ default: Sample }) },
];

function openAt(hash: string) {
  history.replaceState(null, "", `/${hash}`);
  render(<Shell apps={APPS} title="Test" />);
}

function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "Account" }));
  return within(screen.getByRole("group", { name: "Account" }));
}

describe("the session of either backend", () => {
  it("keeps the answer of oneberth.web, with the account pages and no permission", () => {
    expect(sessionOf(WEB)).toEqual({ ...WEB, permissions: [], account: true });
  });

  it("reads a person of oneberth-access as the shell's user", () => {
    expect(sessionOf(ACCESS)).toEqual({
      mode: "providers",
      providers: [{ id: "okta", title: "Okta" }],
      principal: { kind: "user", id: "00u1", name: "Ada", email: "ada@example.com", provider: "" },
      roles: ["orders-editors"],
      permissions: ACCESS.permissions,
      account: false,
    });
  });

  it("reads a service, nobody, and the local mode of oneberth-access", () => {
    const service = sessionOf({
      ...ACCESS,
      principal: { subject: "svc-1", issuer: "https://idp.example", name: "worker", email: null, kind: "service", roles: [] },
    });
    expect(service.principal).toEqual({ kind: "service", id: "svc-1", name: "worker" });

    const nobody = sessionOf({ ...ACCESS, principal: null, permissions: [] });
    expect(nobody).toMatchObject({ mode: "providers", principal: null, roles: [], permissions: [], account: false });

    const local = sessionOf({
      ...ACCESS,
      principal: { subject: "local", issuer: "http://127.0.0.1:8000", name: "Local", email: null, kind: "person", roles: ["editor"] },
      providers: [],
      local: true,
    });
    expect(local).toMatchObject({ mode: "local", providers: [], roles: ["editor"], account: false });
    expect(local.principal).toMatchObject({ kind: "user", id: "local", name: "Local", email: null });
  });

  it("holds either answer in the store in the one shape", async () => {
    serve();
    await loadSession();
    expect(sessionSnapshot()).toMatchObject({
      status: "signed-in",
      session: { mode: "providers", roles: ["neorc/user", "robinauts/user"], permissions: [], account: true },
    });

    serve({ access: true, roles: ["orders-editors"], permissions: ACCESS.permissions });
    await loadSession();
    expect(sessionSnapshot()).toMatchObject({
      status: "signed-in",
      session: {
        mode: "providers",
        principal: { kind: "user", name: "Ada Lovelace", email: "ada@example.com" },
        roles: ["orders-editors"],
        permissions: ACCESS.permissions,
        account: false,
      },
    });
  });
});

describe("the shell on oneberth-access", () => {
  it("shows who is signed in and sign-out, and offers no account page", async () => {
    const fake = serve({ access: true, roles: ["oneberth/admin"], permissions: ACCESS.permissions });
    openAt("#/alpha");
    expect(await screen.findByText("May read orders")).toBeInTheDocument();

    const menu = openMenu();
    expect(menu.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(menu.getByText("ada@example.com")).toBeInTheDocument();
    expect(menu.queryByRole("link")).toBeNull();
    expect(menu.queryByRole("list")).toBeNull();
    expect(screen.getByRole("button", { name: /^Theme: / })).toBeInTheDocument();

    // Sign-out is answered 204, and the sign-in page lists the providers.
    fireEvent.click(menu.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in to Test" })).toBeInTheDocument();
    expect(fake.signedIn).toBe(false);
    expect(screen.getByRole("link", { name: "Sign in with Okta" })).toHaveAttribute(
      "href",
      `/auth/login/okta?return_to=${encodeURIComponent("/#/alpha")}`,
    );
    expect(sessionSnapshot().session).toMatchObject({ principal: null, roles: [], permissions: [] });
  });

  it.each(["tokens", "devices", "services", "nothing"])(
    "leads the address of the account page %s to the application",
    async (page) => {
      const fake = serve({ access: true, roles: ["oneberth/admin"] });
      openAt(`#/account/${page}`);
      expect(await screen.findByText("May not read orders")).toBeInTheDocument();
      expect(location.hash).toBe("#/alpha");
      expect(screen.queryByRole("navigation", { name: "Account" })).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(fake.seen.map((one) => new URL(one.url).pathname)).toEqual(["/auth/session"]);
    },
  );

  it("has no sign-out in the local mode", async () => {
    serve({
      access: true,
      mode: "local",
      user: { id: "local", name: "Local", email: null, provider: "" },
      roles: ["editor"],
    });
    openAt("#/alpha");
    await screen.findByRole("navigation", { name: "Applications" });
    const menu = openMenu();
    expect(menu.getByText("Local")).toBeInTheDocument();
    expect(menu.queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(menu.queryByRole("link")).toBeNull();
  });

  it("forgets the user on a 401 named Unauthenticated", async () => {
    const fake = serve({ access: true });
    openAt("#/alpha");
    const ask = await screen.findByRole("button", { name: "Ask" });
    fake.endSession();
    fireEvent.click(ask);
    expect(await screen.findByRole("heading", { name: "Sign in to Test" })).toBeInTheDocument();
    expect(sessionSnapshot().status).toBe("signed-out");
  });
});

describe("can", () => {
  const session = (permissions: Permission[]): Session => ({ ...sessionOf(ACCESS), permissions });

  it("is true for a pair the session holds, and for no other", () => {
    const editor = sessionOf(ACCESS);
    expect(can(editor, "orders", "read")).toBe(true);
    expect(can(editor, "orders", "write")).toBe(true);
    expect(can(editor, "orders", "delete")).toBe(false);
    expect(can(editor, "invoices", "read")).toBe(false);
    expect(can(editor, "Orders", "read")).toBe(false);
  });

  it("reads * as every resource, or every action", () => {
    expect(can(session([{ resource: "*", action: "*" }]), "invoices", "delete")).toBe(true);
    const reader = session([{ resource: "*", action: "read" }]);
    expect(can(reader, "invoices", "read")).toBe(true);
    expect(can(reader, "invoices", "write")).toBe(false);
    const owner = session([{ resource: "orders", action: "*" }]);
    expect(can(owner, "orders", "delete")).toBe(true);
    expect(can(owner, "invoices", "delete")).toBe(false);
  });

  it("is false on oneberth.web, which lists no permission, and for a session built by hand", () => {
    expect(can(sessionOf(WEB), "orders", "read")).toBe(false);
    expect(can(WEB, "orders", "read")).toBe(false);
  });
});
