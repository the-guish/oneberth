# oneberth specs

oneberth is under a heavy refactoring. Breaking changes are accepted.

## How to read this folder

- This folder holds the current goal. A spec here is the authority.
- [under-review](under-review/README.md) holds the specs written before the refactoring.
  A spec there is a weak reference.
- [core.md](core.md) is the first spec. [sign-in.md](sign-in.md) holds the sign-in from
  a new window.
- [cross-application-calls.md](cross-application-calls.md) holds what a call between two
  applications achieves.
- Later specs will pick parts of the specs under review.

## What the refactoring is likely to change

- The refactoring will likely drop or defer the desktop application.
- The refactoring will likely drop or defer lifecycle management. The launcher does that
  work today: it starts and stops the components.
