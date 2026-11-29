# Examples

Two small applications on oneberth, and a third backend that composes both.

| folder | what it is | port |
|---|---|---|
| [todo](todo) | a to-do list per user: `user_id`, `description`, `done` | 8010 |
| [notes](notes) | the notes of each user: `user_id`, `content` | 8020 |
| [composed](composed) | one backend that serves both | 8000 |

Each application has two roles. A `user` reads and changes their own rows. A
`manager` picks a user and reads that user's rows.

## Starting one

Each folder starts alone, from `examples/`:

    cd examples
    uv run python -m todo
    uv run python -m notes
    uv run python -m composed

The command prints the address to open. The sign-in asks who you are, with no
password:

| person | roles |
|---|---|
| Ada Lovelace | `user` and `manager` |
| Grace Hopper | `user` |
| Alan Turing | `user` |

Sign in as Grace in one browser profile and add a few items. Sign in as Ada in
another, and pick Grace under "As a manager".

- `--local` starts oneberth's local mode. The one person at the machine signs
  in with the printed address and holds every role.
- `--port` names another port. The demo sign-in takes the port after it.
- `--data-dir` names where the SQLite files go. The default is `data/` in the
  application's folder.

## What each part shows

- **A component.** `todo/__init__.py` and `notes/__init__.py` each give oneberth
  a `Component`: a name, a role table and a FastAPI router. Every route
  declares its permission with `permit`.
- **Roles.** A role table names three permissions: `own:read`, `own:write` and
  `all:read`. The `user` role holds the first two and is the default role. The
  `manager` role holds the third, and a grant gives it.
- **Ownership.** oneberth checks the permission. The application checks whose
  row a request names, in the SQL of its `_store.py`.
- **Standing alone.** An application's `__main__.py` composes its one component.
  Its addresses are `/todo/…` or `/notes/…`.
- **Composing.** `composed/__main__.py` imports both components and gives them to
  one `compose_app`. Each keeps its addresses, its roles and its SQLite file.
  A person signs in once and is one user in both.
- **Managers.** `demo.people_config` builds the configuration a TOML file would
  hold: an allow entry for everyone, and a grant of each `manager` role to Ada.

## What is simplified

- The sign-in is `oneberth.web.testing`'s stand-in provider. A deployment names
  Google or Okta in its configuration instead.
- The interface is plain JavaScript modules without a build, not `@oneberth/ui`'s
  shell. Each backend has its own page, `ui/index.html` and `ui/main.js`, which
  imports its applications. [shared-ui](shared-ui) holds what the pages share: the frame, the
  helpers and the styles. `demo.interface_of` gathers them into one directory,
  which stands for the build of a host.
- A manager picks among the users who have a row. oneberth's store lists no users.

## Tests

`tests/test_examples.py` drives each application alone and both composed, in
process. `uv run pytest` runs it with the library's tests.
