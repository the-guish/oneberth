# Sign-in

We want a smooth experience for users that click on the icon rail to operate in an application where they do not have an active session yet.

There are a few constraints imposed by identity providers and browsers:

- An identity provider refuses to show its sign-in page inside a frame.
- A browser blocks a window that opens without a click.

## In a new window

- An application inside the shell signs a person in from a new window.
- The application shows a "Sign in" button in its frame. A click on the button opens the
  new window.
- The new window closes when the sign-in ends. The frame then reloads.
- The shell and the other applications stay as they are during the sign-in.
