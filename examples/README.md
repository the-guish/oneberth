# Examples

Two small applications on oneberth, and a shell that shows both.

These examples are written for the oneberth of [docs/specs](../docs/specs/README.md).
That oneberth is not written yet. The examples say what an application writes, and they
do not run.

| folder | what it is | address |
|---|---|---|
| [identity-provider](identity-provider) | a Keycloak with three people and four groups | `http://localhost:8080` |
| [todo](todo) | a to-do list per user: `user_id`, `description`, `done` | `http://localhost:8010` |
| [notes](notes) | the notes of each user: `user_id`, `content` | `http://localhost:8020` |
| [composed](composed) | the shell: an icon rail over both applications | `http://localhost:8000` |

Each application has two roles. A `user` reads and changes their own rows. A
`manager` picks a user and reads that user's rows.

## Starting them

Each one is a process of its own, started from `examples/`:

    cd examples
    set -a; . ./demo.env; set +a
    docker compose -f identity-provider/compose.yaml up --detach
    uv run python -m todo
    uv run python -m notes
    uv run python -m oneberth.shell composed/shell.toml

- An application starts alone. It serves its own page at its own address.
- The shell starts last, with the addresses of the applications. It shows each one in a
  frame, under an icon of its rail.
- All four addresses are on `localhost`. A browser then keeps each application's session
  in the shell's frames.

## The people

The identity provider has three people. A password is the user name.

| person | user name | groups |
|---|---|---|
| Ada Lovelace | `ada` | `todo-users`, `todo-managers`, `notes-users`, `notes-managers` |
| Grace Hopper | `grace` | `todo-users`, `notes-users` |
| Alan Turing | `alan` | `todo-users`, `notes-users` |

Sign in as Grace in one browser profile and add a few items. Sign in as Ada in another,
and pick Grace under "As a manager".

## What an application writes

| file | what it holds |
|---|---|
| `app.py` | the FastAPI routes, each with the permission it needs |
| `oneberth.toml` | what an operator sets: the address, the identity provider, the shell |
| `roles.toml` | the roles, the permissions of each role and the groups that hold each role |
| `_store.py` | the application's own rows, in SQLite |
| `ui/` | the application's own page |

- **Sign-in.** `Access.from_files(...)` reads the two TOML files, and `access.install(app)`
  adds the `/auth` routes and the session.
- **Permissions.** A route names its permission with `require("own:read")`. oneberth
  checks the permission. The application checks whose row a request names, in the SQL of
  `_store.py`.
- **Roles.** `roles.toml` gives each role its permissions and its groups. An operator
  makes a person a manager in the identity provider, by a group.
- **The page.** The page imports `/auth/oneberth.js`, which oneberth serves. `session()`
  says who is signed in and what they may do. `signIn()` opens the new window when the
  page is in the shell's frame.
- **The shell.** `composed/` holds one TOML file and no code. The shell asks each
  application for its title and its icon.

## What the examples ask of oneberth

The examples use names that oneberth does not have yet. Writing oneberth settles each one.

- `oneberth.Access`, `Principal` and `require`, and the keys of `oneberth.toml` and
  `roles.toml`.
- `GET /auth/session`, and the functions of `/auth/oneberth.js`.
- `python -m oneberth.shell`, the keys of `shell.toml`, and the address where an
  application states its title and its icon.
