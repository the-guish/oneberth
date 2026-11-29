# The shell: how

[The core spec](../specs/core.md) asks for an icon rail and the navigation paths. This
page says how the subpackage `oneberth_access.shell` gives them. The sign-in inside the
shell is in [its own page](sign-in-and-session.md#the-sign-in-in-a-new-window).

## Starting the shell

An operator starts the applications first, each as a process of its own. The shell
starts last, with one file.

```toml
# shell.toml
applications = ["http://localhost:8010", "http://localhost:8020"]
```

    python -m oneberth_access.shell shell.toml --host localhost --port 8000

- `applications` is the whole file. It lists the origins of the applications, in the
  order of the rail.
- An address is an origin, with no path. It is `https`, or `http` on a loopback host.
- An unknown key or a bad address is an error. The shell stops at its start.
- The command needs uvicorn. The extra `oneberth-access[shell]` brings it.
- `create_shell(config)` gives the shell as an ASGI application. A test drives it in
  memory, and an operator may serve it another way.

## What the shell's server holds

The server is static. It serves the page and the list of the addresses.

| Route | What it does |
| --- | --- |
| `GET /_shell/applications` | Lists the addresses of `shell.toml`, in order. |
| `GET /_shell/shell.js` | Serves the page's script. |
| `GET /_shell/shell.css` | Serves the page's stylesheet. |
| `GET` of any other path | Serves the page. |

- The page is three small files of the package. The files have no dependency and no
  build step.
- The server imports nothing of the applications and asks them nothing. The page asks
  them, from the browser.
- The shell holds no session, no cookie and no roles. Each application signs its own
  people in, inside its frame.

## What an application says of itself

An application names its title, its icon and its shell in `oneberth.toml`.

```toml
shell = "http://localhost:8000"

[application]
title = "To-do"
icon = "ui/icon.svg"
```

- `shell` is the origin of the shell. It follows the rules of `public_url`.
- `icon` names an image file, relative to `oneberth.toml`. A missing file is an error at
  the start.
- `GET /auth/application` answers `{"title": …, "icon": …}`. The icon is the URL of
  `GET /auth/icon`, and each value is `null` when not configured.
- The shell's page asks from its own origin. The answer then has
  `Access-Control-Allow-Origin` with the shell's origin, and no credentials.

## The rail and the frames

- The page reads the list, then asks each application for `/auth/application`. The rail
  gets one link per application, with its icon and its title.
- An application may not answer, or have no title or icon. Its entry then shows its host
  as the title, and a plain letter as the icon.
- The rail is a `nav` of links. Each link has a `title` and an `aria-label`, and the
  chosen one has `aria-current`.
- The chosen application fills the rest of the window, in a frame. A frame is made at
  the first visit of its application.
- A frame stays after that, hidden. Going back to an application finds it as it was.

## The paths

- Each application has a path of the shell: a slug of its title, such as `/to-do`. Two
  applications of one title get `/notes` and `/notes-2`.
- A click on an icon sets the path with the History API. The back button returns to the
  application before.
- A path opens its application. `/` and any unknown path open the first one.
- The shell's own files are under `/_shell/`. A slug holds no `_`, so no path of an
  application meets them.

## Framing and the two policies

[OWASP ASVS](references.md#owasp) asks for `frame-ancestors` on every answer.

- An application's middleware adds `Content-Security-Policy: frame-ancestors` to every
  answer. The value is the shell's origin, or `'none'` without a shell.
- The framing is a header of its own. A browser enforces every policy of an answer, the
  application's own included.
- The shell's answers have a policy of their own. It allows the shell's own script,
  style and list, and frames, images and connections to the applications alone.
- The shell's policy ends with `frame-ancestors 'none'`. Nobody frames the shell.
- The policy allows no inline script or style. The page loads both from files.

## One site

- A browser treats the ports of one host as one site. A cookie's `SameSite` and a
  `BroadcastChannel`'s partition follow the site.
- The session cookie is `SameSite=Strict`. A frame then sends it only when the shell and
  its application share one site.
- A browser partitions a `BroadcastChannel` by the site of the top window. The frame and
  the new window of a sign-in then meet only when the shell and the application share
  one site.
- The shell and its applications run on one site. The examples put all of them on
  `localhost`.

## Tests

- The tests of the shell run in memory. They cover the file, each route, the page for
  any path and the policy.
- The tests of an application cover `/auth/application`, `/auth/icon` and
  `frame-ancestors`, in memory.
- A browser journey of the examples runs the shell in Chromium, against the real
  Keycloak. Grace signs in to each application from a new window and moves between them
  on the rail.
