// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page helper of oneberth-access, served at /auth/oneberth.js.
//
//     import { session, signIn, signOut } from "/auth/oneberth.js";
//
// In the shell's frame, `signIn` opens a new window: an identity provider
// refuses to show its page in a frame. The new window ends at /auth/signed-in,
// which tells the frame on a BroadcastChannel, and the frame reloads.

const CHANNEL = "oneberth-access";

// `{ principal: null }`, or `{ principal: { subject, issuer, name, email,
// roles, permissions } }`.
export async function session() {
  const response = await fetch("/auth/session", { headers: { accept: "application/json" } });
  if (!response.ok) throw new Error(`/auth/session answered ${response.status}`);
  return response.json();
}

// For a click handler: a browser blocks a window that opens without a click.
export function signIn() {
  if (window.self === window.top) {
    // The hash too: a page may keep its current screen there.
    const here = location.pathname + location.search + location.hash;
    location.assign(`/auth/login?return_to=${encodeURIComponent(here)}`);
    return;
  }
  const channel = new BroadcastChannel(CHANNEL);
  channel.addEventListener("message", (event) => {
    if (event.data === "signed-in") location.reload();
  });
  // No opener: the identity provider's page gets no hold on this frame.
  window.open(`/auth/login?return_to=${encodeURIComponent("/auth/signed-in")}`, "_blank", "popup,noopener");
}

export async function signOut() {
  const response = await fetch("/auth/logout", { method: "POST" });
  if (!response.ok) throw new Error(`/auth/logout answered ${response.status}`);
  location.reload();
}
