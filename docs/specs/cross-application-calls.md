# Cross-application calls

An application calls a second application. This spec says what such a call achieves.
[docs/architecture/cross-application-calls.md](../architecture/cross-application-calls.md)
says how.

## For a user

- A user works in one application. The user submits an operation to a second application
  from there.
- Both applications have planned that integration. Both have roles defined for it.

## With no user

- An application triggers a batch process on a second application. The trigger needs no
  active user session.
