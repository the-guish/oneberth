# Core

## What oneberth is

oneberth is a library for web applications. It gives them sign-in, roles and a shared
way to move between applications.

- The design follows the recommendations and best practices of the IETF, OWASP and the
  OpenID Foundation.

## Responsibilities

### Sign-in with OpenID Connect

- oneberth implements OpenID Connect. An application signs people in through oneberth.
- oneberth works with Okta and with Keycloak alike. An operator moves from one identity
  provider to the other with a configuration change.

### Role-based access control

- oneberth implements role-based access control. Each application defines its own roles
  and permissions.
- An application has a single TOML file for them. The file holds the roles, the
  permissions of each role and the groups that hold each role.
- The identity provider says which groups a person is in. An operator gives a person a
  role through a group of the identity provider.
- The roles file can name a default role. Every signed-in person holds the default role.


### The icon rail

- oneberth provides an icon rail. A person switches applications on the rail, within the
  same browser window.

## How to build and run

- An application imports the utilities it needs from oneberth, in its own code.
- An application starts standalone.
- An operator can start one or more web applications as independent processes. Then they can start a shell provided by oneberth, with a list of addresses of the applications to compose. The shell provides the icon
  rail and the navigation paths. Each application continues to be fully operative without the shell.
- The shell imports nothing of the applications. The shell is a navigation convenience.


## Planned

This features are planned for the future but they are not required or supported in code at this moment.

- A personal token that a person makes for a script. Oneberth will provide the utilities, including expiring and revoking, each app will keep them in their databases.
- Sessions kept on the server, in the database of each application. This feature is
  subject to evaluation. Until then, a session lives in an encrypted cookie.
- The code keeps a seam for sessions. Every read and write of a session goes through
  three operations: load, save and end. This seam keeps the ability to switch between the two implementations: the encrypted
  cookie and the session on the server.
- `OneberthStore`, a port with the operations that oneberth needs for tokens. The port
  also serves server-side sessions, if they get implemented.
- `OneberthStore` has two implementations: SQLite and PostgreSQL. The PostgreSQL one is
  behind a pip extra and uses `asyncpg`. Users can implement other databases not provided.
