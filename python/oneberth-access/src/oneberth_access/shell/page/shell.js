// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page of the shell: an icon rail over the applications, and a frame for
// each one.
//
// The shell's server lists the addresses of the applications. Each application
// says its title and its icon at /auth/application. A frame is made at the
// first visit of its application and kept after that. Each application has a
// path of the shell: a slug of its title.

const WAIT_MS = 5000;

const rail = document.getElementById("rail");
const frames = document.getElementById("frames");

const listed = await fetch("/_shell/applications");
const { applications } = await listed.json();
const entries = withPaths(await Promise.all(applications.map(describe)));

for (const entry of entries) rail.append(link(entry));
show(chosen());
window.addEventListener("popstate", () => show(chosen()));

// An application that does not answer still gets an entry: its host as the
// title, and no icon.
async function describe(address) {
  let said = null;
  try {
    const response = await fetch(`${address}/auth/application`, { signal: AbortSignal.timeout(WAIT_MS) });
    if (response.ok) said = await response.json();
  } catch {
    said = null;
  }
  const title = typeof said?.title === "string" && said.title !== "" ? said.title : new URL(address).host;
  const icon = typeof said?.icon === "string" ? said.icon : null;
  return { address, title, icon };
}

function slug(text) {
  return text
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

// Two applications of one title get two paths.
function withPaths(described) {
  const taken = new Set();
  return described.map((entry) => {
    const base = `/${slug(entry.title) || "application"}`;
    let path = base;
    for (let n = 2; taken.has(path); n += 1) path = `${base}-${n}`;
    taken.add(path);
    return { ...entry, path, link: null, frame: null };
  });
}

function placeholder(entry) {
  const node = document.createElement("span");
  node.className = "placeholder";
  node.ariaHidden = "true";
  node.textContent = entry.title.charAt(0).toUpperCase();
  return node;
}

function link(entry) {
  const node = document.createElement("a");
  node.href = entry.path;
  node.title = entry.title;
  node.ariaLabel = entry.title;
  if (entry.icon === null) {
    node.append(placeholder(entry));
  } else {
    const image = document.createElement("img");
    image.src = entry.icon;
    image.alt = "";
    image.addEventListener("error", () => image.replaceWith(placeholder(entry)));
    node.append(image);
  }
  node.addEventListener("click", (event) => {
    // A click with a modifier opens the path elsewhere, as a link does.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (location.pathname !== entry.path) history.pushState(null, "", entry.path);
    show(entry);
  });
  entry.link = node;
  return node;
}

// The path's application; the first one for `/` and for any other path.
function chosen() {
  return entries.find((entry) => entry.path === location.pathname) ?? entries[0];
}

function show(entry) {
  if (entry.frame === null) {
    entry.frame = document.createElement("iframe");
    entry.frame.src = `${entry.address}/`;
    entry.frame.title = entry.title;
    frames.append(entry.frame);
  }
  for (const other of entries) {
    if (other.frame !== null) other.frame.hidden = other !== entry;
    if (other === entry) other.link.setAttribute("aria-current", "page");
    else other.link.removeAttribute("aria-current");
  }
}
