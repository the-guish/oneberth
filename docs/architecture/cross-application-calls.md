# Cross-application calls: how

[The spec](../specs/cross-application-calls.md) says what a call between two applications
achieves. This page says how the two applications do it.

## The applications trust each other

- An application already holds the credentials of its database. A call to a second
  application rests on the same trust in the application's own code.
- The second application trusts the calling application about the user. A flaw that lets
  one user act as another is fixed in the calling application.

## The call

- An application calls a second application as itself. The calling application proves
  itself with a secret of its own.
- A call for a user names that user. The second application takes the name as a claim of
  the calling application.
- A call for a batch process acts as a system user. The system user stands for the
  calling application: the to-do application sees the batch calls of notes as `notes-app`.
- Each calling application has its own secret. The second application then tells its
  callers apart, and ends one alone.

## What the second application allows

- The second application gives the calling application a role, in its roles file. The
  role holds the permissions allowed in such a call.
- A role of a calling application holds few permissions. Changing roles stays out of it.
- The second application records the calling application and the user of each call. A
  batch call is recorded under the system user.

```toml
# In the roles file of the to-do application.
[roles.notes-application]
permissions = ["own:add", "all:remind"]
applications = ["notes-app"]
```

## The proof of the caller

- The proof is a fixed secret today. Each application reads the secret from its
  configuration.
- The code keeps a seam for the proof. One operation answers which application is
  calling.
- The seam lets another proof replace the secret: a token of Okta, of Keycloak or of AWS
  Cognito, checked by its signature.
- The rest of a call is the same with either proof: the role, the permissions and the
  named user.

## Other ways, set aside

- **The browser calls the second application.** The page uses the user's own session
  there. It serves no batch process.
- **A token that names the user.** The identity provider issues a token for one user at
  one application ([RFC 8693](https://www.rfc-editor.org/rfc/rfc8693.html), token
  exchange). A compromised application then acts for its signed-in users alone. It needs
  more of the identity provider, and it serves no batch process either.

## Code to start from, for a token as the proof

- An earlier package checked a bearer token of the identity provider by its signature.
  oneberth-access leaves that code out.
- The code is in
  [`_tokens.py` of commit 2006fb5](https://github.com/the-guish/oneberth/blob/2006fb5aadf834f4aba8d66ba9d2a85d58ef58b3/python/oneberth-access/src/oneberth_access/_tokens.py),
  the head of pull request 13.

## What the package builds

### The keys of the second application

```toml
# In oneberth.toml of the to-do application.
[callers.notes-app]
secret_env = "TODO_CALLER_NOTES_APP_SECRET"
```

- Each table under `callers` is a calling application. Its key names the application
  and its system user.
- A secret of a caller has 32 characters or more. Two callers of one secret are an
  error.
- A role names its calling applications in the key `applications`.
  [Roles](roles.md#a-calling-application-holds-a-role) has the rules.

### The keys of the calling application

```toml
# In oneberth.toml of the notes application.
[calls.todo]
url = "http://localhost:8010"
secret_env = "NOTES_CALLS_TODO_SECRET"
```

- Each table under `calls` is an application to call. Its key is the calling
  application's own name for it.
- `url` is an origin, with the rules of `public_url`.
- The variable of `[calls.todo]` holds the secret of `[callers.notes-app]`.

### The two headers

- A call sends `Authorization: Bearer <secret>`. A call for a user also sends
  `Oneberth-User: <subject>`.
- The subject is the `sub` claim of the identity provider. Both applications use one
  identity provider, and a subject names one person in both.

### Who is asking

- A request with `Authorization: Bearer` is a call. The application reads no session
  cookie for it.
- An `Authorization` header of another scheme is no call. A proxy may add one to the
  requests of a browser, and the session serves them as ever.
- The secret is compared in constant time with the secret of every caller. A call that
  proves no caller gets a 401 `Unauthenticated`, on every route.
- A browser sends an `Authorization` header to another origin only when that origin
  allows it. A write by a call then needs no `Origin` header.

| `Principal` | a call for a user | a batch call |
| --- | --- | --- |
| `subject` | the subject of `Oneberth-User` | the caller's name, such as `notes-app` |
| `name` | the subject | the caller's name |
| `issuer` | the configured issuer | the configured issuer |
| `email` | `None` | `None` |
| `application` | the caller's name | the caller's name |

- A call brings the subject of its user alone. `name` then holds the subject.
- `roles` holds each role that lists the caller. `permissions` holds the permissions of
  those roles.
- `application` is `None` for a person's session. An application reads it to tell a
  call from a person.
- `require` and `signed_in` read the principal alone. They work on a call unchanged.

### The record of a call

```text
call of notes-app as 6f1c…: POST /api/items
```

- The package logs one INFO line for each accepted call, on the logger
  `oneberth_access`. The line names the caller, the user or the system user, the method
  and the path.
- An application reads `who.application` for records of its own.

### `access.calling`

```python
async with access.calling("todo", user=who) as todo:
    answer = await todo.post("/api/items", json={"description": note.content})

async with access.calling("todo") as todo:
    await todo.post("/api/reminders", json={"description": "Review your notes"})
```

- `calling` gives an `httpx2.AsyncClient`. The client has the `base_url` of the call, a
  timeout of five seconds and the proof.
- `user` is a `Principal` or a subject. A call without a user acts as the system user.
- An unknown name raises a `ConfigError`. The error names the missing table.
- The proof goes to the origin of the call alone. A request to another origin raises an
  error before it leaves.
- The `transport` of `Access` carries the calls too. `transport_to` of
  `oneberth_access.testing` joins several places in one transport, and a test runs two
  applications in memory.

### The seam on each side

- The second application asks `Callers` which application a credential proves.
  `SecretCallers` answers from the configured secrets.
- The calling application proves itself with an `httpx2.Auth`. `SecretProof` sends the
  secret.
- A token of an identity provider replaces both. Its `Auth` sends the token, and a
  check of its signature answers `Callers`.
