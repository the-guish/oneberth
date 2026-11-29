# Core

## What oneberth is

oneberth is a library for web applications. It gives them sign-in, roles and a shared
way to move between applications.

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

### API tokens

- A service sends an access token of the identity provider. An application checks the
  token's signature against the keys of the identity provider.

### No store

- oneberth keeps no data of its own. An application needs a configuration file and its
  roles file.

### The icon rail

- oneberth provides an icon rail. A person switches applications on the rail, within the
  same browser window.

## How to build and run

- An application imports the utilities it needs from oneberth, in its own code.
- An application starts standalone.
- An operator can start one more web application, the shell. The shell provides the icon
  rail and the navigation paths.
- The shell imports nothing of the applications. The shell is a navigation convenience.


## Planned

This features are planned for the future but they are not required or supported in code at this moment.

- A personal token that a person makes for a script.
