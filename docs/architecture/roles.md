# Roles: how

[The core spec](../specs/core.md) says each application defines its own roles and
permissions. This page says how the package `oneberth-access` checks them. The sign-in and
the session are in [their own page](sign-in-and-session.md).

## The roles file

An application has one TOML file for its roles.

```toml
default_role = "user"

[roles.user]
permissions = ["own:read", "own:add", "own:write"]
groups = ["todo-users"]

[roles.manager]
permissions = ["all:read"]
groups = ["todo-managers"]

[roles.notes-application]
permissions = ["own:add", "all:remind"]
applications = ["notes-app"]
```

- A permission is an opaque string. The application chooses its form.
- `permissions`, `groups` and `applications` are lists of strings. Each one is optional
  and empty by default.
- A role inherits nothing. A person of two roles holds the permissions of both.
- An unknown key is an error, at the top or inside a role. The error names the file and
  the role.
- The key `roles` of `oneberth.toml` names the roles file. The path is relative to
  `oneberth.toml`.
- An application without the key has no roles. Every `require` then answers 403.

## A group gives a role

- The identity provider says which groups a person is in. `groups_claim` names the claim
  of the ID token that lists them.
- A group gives each role that lists it. An operator makes a person a manager through a
  group of the identity provider.
- `default_role` names a role of the file. Every signed-in person holds it, with no group.

## A calling application holds a role

[Cross-application calls](cross-application-calls.md) says how one application calls
another.

- `applications` lists the calling applications of a role. A call of `notes-app` holds
  each role that lists `notes-app`.
- The default role is for signed-in people. A call holds the roles that list its
  application alone.
- A role of a calling application holds few permissions. The role of notes adds an
  item and changes none.

## What the session keeps

- The session keeps the groups that the roles file names. The other groups stay out of
  the cookie, and the cookie stays small.
- Each request computes the roles and the permissions again, from those groups and the
  roles file. A check with the identity provider that brings new groups changes the roles.
- The roles file is read at the start of the application. A group added to the file
  reaches a session at its next check.

## The dependency `require`

```python
AllReader = Annotated[Principal, Depends(require("all:read"))]

@app.get("/api/users")
async def users(who: AllReader) -> list[UserView]: ...
```

- `require(permission)` gives the `Principal` of the request. The principal holds its
  roles and its permissions.
- A request without a session gets a 401 `Unauthenticated`. A person without the
  permission gets a 403 `Forbidden`.
- A permission that no role holds is a typo, or a missing roles file. `require` logs one
  warning for it and answers 403.
- `require` checks the permission alone. The application checks whose row a request
  names.

## What `/auth/session` says

```json
{
  "principal": {
    "subject": "6f1c…",
    "issuer": "http://localhost:8080/realms/examples",
    "name": "Ada Lovelace",
    "email": "ada@example.com",
    "roles": ["manager", "user"],
    "permissions": ["all:read", "own:read", "own:write"]
  }
}
```

- `roles` and `permissions` are sorted lists. A page reads them to show what a person may
  do.
- The page shows, and the backend decides. Each request meets `require` again.

## Tests

- `StandInIdentityProvider.config(public_url, roles=...)` gives a test the application's
  roles. A test signs a person in with groups, and the stand-in puts them in the ID token.
- One test file checks `require` against a real Keycloak, in Docker.
