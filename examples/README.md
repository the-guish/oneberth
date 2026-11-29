# Examples

Two small applications on oneberth, and a shell that shows both.

These examples are written for the oneberth of [docs/specs](../docs/specs/README.md).
Everything runs, on the package [`oneberth-access`](../python/oneberth-access): the
sign-in, the session, the roles, the API and the page of each application, and the shell.

- A page imports `/auth/oneberth.js`, the page helper of `oneberth-access`.
- The shell is `oneberth_access.shell`. `composed/` holds its one file.

| folder | what it is | address |
|---|---|---|
| [identity-provider](identity-provider) | a Keycloak with three people and three groups | `http://localhost:8080` |
| [todo](todo) | a to-do list per user: `user_id`, `description`, `done` | `http://localhost:8010` |
| [notes](notes) | the notes of each user: `user_id`, `content` | `http://localhost:8020` |
| [composed](composed) | the shell: an icon rail over both applications | `http://localhost:8000` |
| [tests](tests) | the tests of both backends in memory, and a browser journey | |

Each application has two roles for people. A `user` reads and changes their own rows. A
`manager` picks a user and reads that user's rows. To-do has a third role, for the calls
of notes.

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
    uv run python -m oneberth_access.shell composed/shell.toml

- An application starts alone. It serves its API and its page at its own address.
- The shell starts last, with the addresses of the applications. It shows each one in a
  frame, under an icon of its rail.
- Open `http://localhost:8000`. The to-do frame shows "Sign in", and a click opens a new
  window at Keycloak.
- All four addresses are on `localhost`, which a browser treats as one site. The browser
  then keeps each application's session in the shell's frames.

## Notes calls to-do

Notes calls to-do in two ways. Both need to-do running at `http://localhost:8010`.

- **For a user.** Each note has a "Make it a to-do" button. Notes then calls to-do's
  `POST /api/items` for the signed-in person, and the note becomes an item of that
  person.
- **For a batch process.** `uv run python -m notes.remind`, from `examples/` with the
  secrets of `demo.env`, calls to-do's `POST /api/reminders`. To-do adds "Review your
  notes" for every user it knows. The command runs no server and holds no session.

The keys of the call are in four files.

| file | key | what it holds |
|---|---|---|
| `notes/oneberth.toml` | `[calls.todo]` | the address of to-do, and the variable of the secret |
| `todo/oneberth.toml` | `[callers.notes-app]` | the variable of the same secret |
| `todo/roles.toml` | `[roles.notes-application]` | what a call of `notes-app` may do |
| `demo.env` | `NOTES_CALLS_TODO_SECRET`, `TODO_CALLER_NOTES_APP_SECRET` | one secret, under both names |

- A call of notes holds fewer permissions than a person. The role `notes-application`
  holds `own:add` and `all:remind`, and the role `user` holds `own:read`, `own:add` and
  `own:write`.
- `own:add` adds an item. A call of notes reads, changes and deletes no item.
- `all:remind` sends the reminders. `notes-application` alone holds it, and a person
  gets a 403.
- To-do logs one line for each call of notes, with the user. The batch calls show the
  system user `notes-app`.
- The to-do page loads its list again when its frame comes back into view. An item made
  from a note then shows in the shell.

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

The browser journeys of `tests/` run at a Keycloak in Docker. One signs Grace in on the
to-do page alone. The other signs her in to both applications in the shell, and moves
between them on the rail. She makes a note a to-do, and finds the item in to-do. `uv run pytest examples/tests -m docker` runs both, and
`ONEBERTH_TEST_CHROMIUM` names a Chromium when Playwright has none of its own.

## What an application writes

| file | what it holds |
|---|---|
| `app.py` | `create_app`: the FastAPI routes, each with the permission it needs |
| `__main__.py` | the start: the real configuration, the store and uvicorn |
| `oneberth.toml` | what an operator sets: the address, the identity provider, the roles file, the shell, the title and the icon |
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
- **The shell.** `composed/` holds one TOML file and no code. The shell's page asks each
  application for its title and its icon, at `/auth/application`.
- **Framing.** `shell` in `oneberth.toml` names the shell's origin. That origin alone may
  show the application in a frame.
