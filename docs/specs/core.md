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
  permissions of each role and the people who hold each role.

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

- Facilitate apps to emit and validate API tokens.
