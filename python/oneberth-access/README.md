# oneberth-access

Sign-in with OpenID Connect, the session and the roles, for a FastAPI application. The
identity provider is Okta, Keycloak or another OpenID Connect provider.

- The backend signs people in, as [RFC 10017](https://www.rfc-editor.org/rfc/rfc10017.html)
  recommends. The browser holds a sealed cookie, and no token reaches a script in the page.
- The identity provider issues every token. The package keeps no store.
- A group of the identity provider gives a role, and a role gives permissions. A route
  names the permission it needs.

```python
from typing import Annotated

from fastapi import Depends, FastAPI
from oneberth_access import Access, Principal, require, signed_in

app = FastAPI()
Access.from_file("oneberth.toml").install(app)


@app.get("/me")
async def me(who: Annotated[Principal, Depends(signed_in)]) -> str:
    return who.name


@app.get("/reports")
async def reports(who: Annotated[Principal, Depends(require("all:read"))]) -> str:
    return f"{who.name} holds {sorted(who.roles)}"
```

`install` adds `GET /auth/session`, `GET /auth/login?return_to=…`, `GET /auth/callback`
and `POST /auth/logout`. The identity provider sends the browser back to
`{public_url}/auth/callback`.

## The page helper

`install` also serves `GET /auth/oneberth.js`, an ES module for the application's page.

```js
import { session, signIn, signOut } from "/auth/oneberth.js";

const { principal } = await session(); // null, or { name, roles, permissions, … }
button.addEventListener("click", signIn);
```

- `session()` gives the JSON of `GET /auth/session`. `signOut()` ends the session and
  reloads the page.
- `signIn()` runs in a click handler. In a window of its own, the page goes to the
  identity provider and comes back.
- An identity provider refuses to show its page in a frame. In a frame, `signIn()` opens
  a new window, and the frame reloads when the sign-in ends.
- The new window ends at `GET /auth/signed-in`, which tells the frame and closes itself.
  The page loads its script from `GET /auth/signed-in.js`, with no inline script.

## The configuration file

```toml
public_url = "http://localhost:8010"
session_secret_env = "TODO_SESSION_SECRET"
session_hours = 8        # optional
recheck_minutes = 5      # optional
roles = "roles.toml"     # optional, relative to this file
shell = "http://localhost:8000"            # optional

[identity_provider]
issuer = "http://localhost:8080/realms/examples"
client_id = "todo"
client_secret_env = "TODO_CLIENT_SECRET"
groups_claim = "groups"                    # optional
scopes = ["openid", "profile", "email"]    # optional

[application]                              # optional
title = "To-do"
icon = "ui/icon.svg"                       # relative to this file
```

- A secret is the name of an environment variable. The session secret holds 32 characters
  or more.
- `groups_claim` is a dotted path in the ID token. The principal holds the strings found
  there as its groups.
- A session lasts `session_hours` at most. The identity provider confirms it again every
  `recheck_minutes`.
- An unknown key stops the application. Moving from Okta to Keycloak changes the
  `[identity_provider]` table alone.
- `shell` is the origin of the shell that may show the application in a frame. Every
  answer has `Content-Security-Policy: frame-ancestors` with that origin, or `'none'`.
- `GET /auth/application` gives the title and the URL of the icon to the shell's page.
  `GET /auth/icon` serves the icon.

## The shell

The shell is an icon rail over applications that run apart. Each application shows in a
frame of its own.

```toml
# shell.toml
applications = ["http://localhost:8010", "http://localhost:8020"]
```

    pip install 'oneberth-access[shell]'
    python -m oneberth_access.shell shell.toml --host localhost --port 8000

- `applications` lists the origins of the applications, in the order of the rail. The
  file holds that key alone.
- The page asks each application for `GET /auth/application`. An application that does
  not answer shows its host and a plain icon.
- Each application has a path of the shell, a slug of its title, such as `/to-do`. The
  back button returns to the application before.
- The shell imports nothing of the applications and holds no session. Each application
  signs its own people in, inside its frame.
- The shell and its applications run on one site, such as `localhost`. The
  `SameSite=Strict` cookie and the `BroadcastChannel` of the sign-in need it.
- `create_shell(load_shell_config("shell.toml"))` gives the ASGI application. The extra
  brings uvicorn for the command alone.

## The roles file

```toml
default_role = "user"            # optional

[roles.user]
permissions = ["own:read", "own:write"]
groups = ["todo-users"]          # optional

[roles.manager]
permissions = ["all:read"]
groups = ["todo-managers"]

[roles.notes-application]
permissions = ["own:add"]
applications = ["notes-app"]     # optional
```

- A permission is an opaque string. The application chooses its form.
- A group of the identity provider gives each role that lists it. Every signed-in person
  holds the default role.
- A calling application holds each role that lists it in `applications`. A call holds no
  default role.
- A role inherits nothing. An unknown key stops the application, and the error names the
  role.
- `require` answers 401 to nobody, and 403 to a person whose roles lack the permission.
  A permission that no role holds logs a warning.
- `GET /auth/session` lists the roles and the permissions of the person.
- `oneberth_access.testing` holds a stand-in identity provider for an application's tests.
  `idp.config(public_url, roles=load_roles("roles.toml"))` gives it the roles.

## Calls between applications

An application calls a second application as itself, for a user or for a batch process.
Each calling application proves itself with a secret of its own.

```toml
# oneberth.toml of the second application
[callers.notes-app]
secret_env = "TODO_CALLER_NOTES_APP_SECRET"

# oneberth.toml of the calling application
[calls.todo]
url = "http://localhost:8010"
secret_env = "NOTES_CALLS_TODO_SECRET"
```

```python
async with access.calling("todo", user=who) as todo:  # an httpx2.AsyncClient
    await todo.post("/api/items", json={"description": "write the compiler"})

async with access.calling("todo") as todo:  # the system user notes-app
    await todo.post("/api/reminders", json={"description": "Review your notes"})
```

- A call sends `Authorization: Bearer <secret>`, and `Oneberth-User: <subject>` for a
  user. A request with `Authorization: Bearer` reads no session cookie.
- A call for a user acts as that subject. A batch call acts as the system user, named
  after the caller.
- `who.application` names the calling application, and is `None` for a person. The
  package logs one INFO line for each accepted call.
- A secret that proves no caller gets a 401. A call holds the roles that list its
  application, and `require` checks them.
- `transport_to` of `oneberth_access.testing` joins the stand-in identity provider and
  other applications in one transport. A test then runs two applications in memory.
