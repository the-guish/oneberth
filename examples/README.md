# Examples

Two small applications on oneberth, and a shell that shows both.

These examples are written for the oneberth of [docs/specs](../docs/specs/README.md).
The applications run today, on the package [`oneberth-access`](../python/oneberth-access):
the sign-in, the session, the roles, the API and the page of each application.

- A page imports `/auth/oneberth.js`, the page helper of `oneberth-access`.
- The shell waits for a later step. `composed/` says what it will read.

| folder | what it is | address |
|---|---|---|
| [identity-provider](identity-provider) | a Keycloak with three people and three groups | `http://localhost:8080` |
| [todo](todo) | a to-do list per user: `user_id`, `description`, `done` | `http://localhost:8010` |
| [notes](notes) | the notes of each user: `user_id`, `content` | `http://localhost:8020` |
| [composed](composed) | the shell: an icon rail over both applications (later) | `http://localhost:8000` |
| [tests](tests) | the tests of both backends in memory, and a browser journey | |

Each application has two roles. A `user` reads and changes their own rows. A
`manager` picks a user and reads that user's rows.

The two applications give a role in two ways.

- To-do gives each role through a group. `todo-users` holds `user`, and `todo-managers`
  holds `manager`.
- Notes names `user` as its default role. Every signed-in person holds it, and
  `notes-managers` holds `manager`.

## Starting them

Each one is a process of its own, started from `examples/`:

    cd examples
    set -a; . ./demo.env; set +a
    docker compose -f identity-provider/compose.yaml up --detach
    uv run python -m todo
    uv run python -m notes

- An application starts alone. It serves its API and its page at its own address.
- The shell will start last, with the addresses of the applications. It will show each
  one in a frame, under an icon of its rail.
- All four addresses are on `localhost`. A browser then keeps each application's session
  in the shell's frames.

## The people

The identity provider has three people. A password is the user name.

| person | user name | groups |
|---|---|---|
| Ada Lovelace | `ada` | `todo-users`, `todo-managers`, `notes-managers` |
| Grace Hopper | `grace` | `todo-users` |
| Alan Turing | `alan` | `todo-users` |

Open `http://localhost:8010`, sign in as Grace and add a few items. Sign in as Ada in
another browser profile, and pick Grace under "As a manager". The tests of `tests/` drive
the whole API.

The browser journey of `tests/` signs Grace in on the to-do page, at a Keycloak in Docker.
`uv run pytest examples/tests -m docker` runs it, and `ONEBERTH_TEST_CHROMIUM` names a
Chromium when Playwright has none of its own.

## What an application writes

| file | what it holds |
|---|---|
| `app.py` | `create_app`: the FastAPI routes, each with the permission it needs |
| `__main__.py` | the start: the real configuration, the store and uvicorn |
| `oneberth.toml` | what an operator sets: the address, the identity provider, the roles file |
| `roles.toml` | the roles, the permissions of each role and the groups that hold each role |
| `_store.py` | the application's own rows, in SQLite |
| `ui/` | the application's own page |

- **Sign-in.** `Access.from_file(...)` reads `oneberth.toml` and the roles file it names.
  `access.install(app)` adds the `/auth` routes and the session.
- **Permissions.** A route names its permission with `require("own:read")`. oneberth
  checks the permission. The application checks whose row a request names, in the SQL of
  `_store.py`.
- **Roles.** `roles.toml` gives each role its permissions and its groups. An operator
  makes a person a manager in the identity provider, by a group.
- **Tests.** `oneberth_access.testing` signs people in through a stand-in identity
  provider. `create_app` takes the configuration and the store, so a test builds the
  application in memory.
- **The page.** The page imports `/auth/oneberth.js`. `session()` says who is signed in
  and what they may do. `signIn()` opens a new window when the page is in the shell's
  frame.
- **The shell** (later). `composed/` holds one TOML file and no code. The shell will ask
  each application for its title and its icon.

## What the examples ask of oneberth

The shell uses names that oneberth does not have yet. Writing oneberth
settles each one.

- `python -m oneberth.shell`, the keys of `shell.toml`, and the address where an
  application states its title and its icon.
- The keys of `oneberth.toml` that name the shell and the application's title and icon.
