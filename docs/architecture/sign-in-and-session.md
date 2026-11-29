# Sign-in and session: how

[The core spec](../specs/core.md) says an application signs people in through oneberth.
This page says how the package `oneberth-access` does it. The outside documents it
follows are in [the references](references.md).

## The application signs people in

- The application is a confidential client of the identity provider. The backend holds
  the client secret, and the tokens stay in the backend.
- The sign-in is the authorization code flow, with PKCE, a state and a nonce.
- The backend checks the ID token: its signature, issuer, audience, expiry and nonce. An
  ID token signed with a symmetric algorithm is refused.
- The discovery document names the issuer. A sign-in stops when that issuer differs from
  the configured one.
- A sign-in returns the browser to a path of the application. Any other address becomes
  `/`.

## The configuration

An application has one TOML file for sign-in and session.

```toml
public_url = "https://todo.example.com"
session_secret_env = "TODO_SESSION_SECRET"
session_hours = 8
recheck_minutes = 5
roles = "roles.toml"
shell = "https://apps.example.com"

[identity_provider]
issuer = "https://id.example.com/realms/main"
client_id = "todo"
client_secret_env = "TODO_CLIENT_SECRET"
groups_claim = "groups"
scopes = ["openid", "profile", "email"]

[application]
title = "To-do"
icon = "ui/icon.svg"
```

- A secret comes from an environment variable. The file names the variable.
- `groups_claim` names the claim of the ID token that lists the groups of a person. A
  dotted path reaches a claim inside another.
- `roles` names the roles file, relative to this file. [Roles](roles.md) says what the
  roles file holds.
- `session_hours`, `recheck_minutes`, `groups_claim` and `scopes` are optional. The
  example shows their defaults. `roles` is optional too.
- `shell` names the origin of the shell that may show the application in a frame. The
  key is optional.
- `[application]` holds the title and the icon that the shell shows. The icon is an
  image file, relative to this file, and both keys are optional.
- The `[identity_provider]` table is the whole difference between Okta and Keycloak. An
  operator moves from one to the other by changing that table.
- An address is `https`. Plain `http` serves a loopback host alone.
- An unknown key is an error. The application stops at its start.

## The routes

`Access.install(app)` adds nine routes to the application.

| Route | What it does |
| --- | --- |
| `GET /auth/session` | Says who is signed in, or nobody. |
| `GET /auth/login` | Sends the browser to the identity provider. `return_to` names the path to come back to. |
| `GET /auth/callback` | Receives the browser back, checks the answer and starts the session. |
| `POST /auth/logout` | Ends the session. |
| `GET /auth/oneberth.js` | Serves the page helper. |
| `GET /auth/signed-in` | Ends a sign-in in a new window. The page tells the frame and closes its window. |
| `GET /auth/signed-in.js` | Serves the script of `/auth/signed-in`. |
| `GET /auth/application` | Says the title of the application and the URL of its icon, for the shell. |
| `GET /auth/icon` | Serves the icon of the application. |

Every answer has `Content-Security-Policy: frame-ancestors`, with the shell's origin
or `'none'`. [The shell's page](shell.md#framing-and-the-two-policies) says why.

A handler asks for the person with the dependency `signed_in`. A request without a
session gets a 401. A handler names the permission it needs with
[`require`](roles.md#the-dependency-require).

## The page helper

The page of an application imports oneberth's helper.

```js
import { session, signIn, signOut } from "/auth/oneberth.js";
```

- `session()` gives the JSON of `/auth/session`. The page reads `principal.permissions`
  to show what a person may do.
- `signIn()` runs in a click handler. A browser blocks a window that opens without a
  click.
- A page in a window of its own signs in within that window. `signIn()` sends it to
  `/auth/login`, and the sign-in returns to the page's path, query and hash.
- A page may keep its current screen in the hash. A person then comes back to the
  screen they left.
- `signOut()` posts to `/auth/logout`. The page then reloads.
- The helper is a few small files of the package. The files have no dependency and no
  build step.

## The sign-in in a new window

[The sign-in spec](../specs/sign-in.md) asks for a new window when the application is in
the shell's frame. An identity provider refuses to show its page in a frame.

- In a frame, `signIn()` opens a new window at `/auth/login`. The sign-in in that window
  returns to `/auth/signed-in`.
- `/auth/signed-in` posts a message on a `BroadcastChannel` and closes its window. The
  frame receives the message and reloads.
- An identity provider's page may cut the new window off from its opener. A message
  through `window.opener` then reaches nobody.
- A `BroadcastChannel` joins the pages of one origin. The frame and the new window are
  pages of the application's origin.
- A browser partitions a `BroadcastChannel` by the site of the top window. The shell and
  its applications then need one site, as the `SameSite=Strict` cookie does.
- The new window opens with `noopener`. The identity provider's page gets no hold on the
  frame.
- A browser may refuse to close the window. The page then says the person is signed in
  and may close it.
- A Content-Security-Policy may refuse inline scripts. `/auth/signed-in` loads its
  script from `/auth/signed-in.js`.

## The session

- The session lives in an encrypted cookie. The server keeps nothing.
- The cookie holds the name, subject and email of the person, the groups that the roles
  file names, the refresh token, the time of the last check and the end of the session.
- Fernet seals the cookie, under a key derived from the session secret. The browser
  holds the session and reads none of it.
- The cookie is `HttpOnly` and `SameSite=Strict`. Over `https` the cookie is also
  `Secure`, and its name starts with `__Host-`.
- A session lasts `session_hours` at most. A new sign-in starts another session.
- The application asks the identity provider again every `recheck_minutes`, with the
  refresh token. A refusal ends the session, and a new ID token brings the groups of now.
- An identity provider out of reach changes nothing for a moment. The session serves as
  it is, and the application asks again shortly.
- A sign-out clears the cookie. The application also revokes the refresh token at the
  identity provider, so a copy of the cookie ends at its next check.
- A write that carries the session cookie names its origin. The application refuses a
  write from any origin but its own.

## The seam for sessions

- Every read and write of a session goes through three operations: load, save and end.
  `CookieSessions` implements the three on the cookie.
- A session kept on the server would be a second implementation of the same three. The
  rest of the package stays as it is.
- The three operations are asynchronous. A database fits behind them.
- The check with the identity provider sits above the seam. Both implementations share
  the check.

## Tests

- `oneberth_access.testing` holds a stand-in identity provider. An application's tests
  sign people in against the stand-in, in memory.
- One test file runs the package against a real Keycloak, in Docker.
- A browser journey of the examples runs the to-do page in Chromium. Grace signs in at
  the real Keycloak, adds an item and signs out.
- A second journey runs the shell. Grace signs in to each application in its frame, from
  a new window.
