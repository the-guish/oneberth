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
permissions = ["items:create-for-user"]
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

## Details likely to change

- The key `applications` of the roles file, and the names of the configuration keys.
- How a call names its user, and the name of a system user.
