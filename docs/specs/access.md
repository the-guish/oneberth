# oneberth-access: sign-in, sessions and roles for a FastAPI application

`oneberth-access` is a Python package for FastAPI. An application installs it, writes a
policy file, and names a resource and an action on each route. The package does the rest:
the sign-in, the session, the check of a bearer token and the decision of a permission.

- The backend signs a person in against an OpenID Connect provider, such as Okta or Keycloak.
- The browser holds a sealed cookie. No token reaches a script in the page.
- The provider issues every token. The package keeps no store.
- The package depends on none of `oneberth`. An application needs one or the other.

## Words

- **Provider**: an OpenID Connect issuer: an Okta authorization server, a Keycloak realm.
- **Principal**: who is asking: a person or a service, with a subject, a name, a verified
  email and roles.
- **Session**: a signed-in person in one browser. It lives in a cookie.
- **Bearer**: an access token of the provider, sent by a service or a CLI.
- **Policy file**: the application's roles and what each may do, as Casbin rules.
- **Role**: a name the policy file gives permissions to. A group of the provider is one too.
- **Recheck**: the question to the provider whether a session still stands.

## Why the backend signs in

The IETF's current best practice is [RFC 10017, BCP 212, "OAuth 2.0 for Browser-Based
Applications"](https://www.rfc-editor.org/rfc/rfc10017.html) (August 2026). It describes three
patterns and ranks them:

> Each of these architectural patterns offers a different trade-off between security and
> simplicity. The patterns in this section are presented in decreasing order of security.
> — [section 6](https://www.rfc-editor.org/rfc/rfc10017.html#section-6)

The first is the backend for frontend (BFF), where a backend holds the tokens and the browser
holds a cookie. The last is a client in the browser, which holds the tokens itself.

> This architecture is strongly recommended for business applications, sensitive applications,
> and applications that handle personal data.
> — on the BFF, [section 6.1.4.3](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.4.3)

> This architecture is not recommended for business applications, sensitive applications, and
> applications that handle personal data.
> — on the client in the browser,
> [section 6.3.4.3](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.3.4.3)

The reason is a script injected into the page. It can start a sign-in of its own:

> There are no practical security mechanisms for frontend applications that counter this
> attack scenario. Short access token lifetimes and refresh token rotation are ineffective,
> since the attacker has a fresh, independent set of tokens.
> — [section 5.1.3](https://www.rfc-editor.org/rfc/rfc10017.html#section-5.1.3)

A backend closes both ways to a token:

> Since tokens are only available to the BFF, there are no tokens available to extract from
> the browser […]. The BFF is a confidential client, which prevents the attacker from running
> a new flow within the browser […].
> — [section 6.1](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1)

OWASP points the same way, with less force.

> Verify that tokens are only sent to components that strictly need them. For example, when
> using a backend-for-frontend pattern for browser-based JavaScript applications, access and
> refresh tokens shall only be accessible for the backend.
> — [ASVS 5.0, requirement 10.1.1](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x19-V10-OAuth-and-OIDC.md),
> level 2

> Do not store authentication tokens, session IDs, JWTs, refresh tokens, or any credential in
> `localStorage` or `sessionStorage`. These APIs are accessible to any JavaScript executing in
> the origin, so a single XSS vulnerability discloses every token. Use `HttpOnly; Secure;
> SameSite=Strict` cookies (preferred) or a Backend-for-Frontend (BFF) pattern.
> — [OWASP Session Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)

> Do not store session identifiers in local storage as the data is always accessible by
> JavaScript. Cookies can mitigate this risk using the `httpOnly` flag.
> — [OWASP HTML5 Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html),
> "Local Storage"

The pattern has a cost, and one risk it leaves open. The RFC names both:

> The architecture of a BFF is significantly more complicated than a browser-only application.
> — [section 6.1.4.3](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.4.3)

> Note that client hijacking is an attack scenario that is inherent to the nature of
> browser-based applications. As a result, nothing will be able to prevent such attacks apart
> from stopping the execution of malicious code in the first place.
> — [section 6.1.4.1](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.4.1)

- A script injected into the page can still send requests as the person, while the page is open.
- The application keeps that script out: an escaped interface and a Content Security Policy.

### Which pattern this is

The application is its own API, so the backend forwards nothing. The RFC covers that case twice.

> […] an application relying on both internal and external resource servers can choose to host
> the internal resource server alongside the BFF. In that scenario, requests to the internal
> resource server are handled directly at the BFF, without the need to forward requests over
> the network.
> — [section 6.1.2.5](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.2.5)

> Instead of using access tokens, the application can rely on server-side cookie-based session
> state to keep track of the user's authentication status. The security guidelines to protect
> the session cookie are discussed in Section 6.1.3.2.
> — [section 7.1](https://www.rfc-editor.org/rfc/rfc10017.html#section-7.1)

- The package is a BFF whose resource server is the application itself.
- It sends no token to another API, so the proxy rules of section 6.1.3.6 have no object here.
- An application that calls another API with the person's token is out of scope.

## How each requirement is met

| requirement | source | here |
|---|---|---|
| "the BFF MUST act as a confidential client" | RFC 10017, 6.1.3.1 | A sign-in needs a client secret. A provider without one signs nobody in. |
| "the BFF MUST use the OAuth 2.0 Authorization Code grant" | RFC 10017, 6.1.3.1 | The code flow, with PKCE (S256), `state` and `nonce`, on Authlib. |
| "The BFF MUST enable the Secure flag for its cookies." | RFC 10017, 6.1.3.2 | Always, on `https`. A loopback origin over `http` is the one exception. |
| "The BFF MUST enable the HttpOnly flag for its cookies." | RFC 10017, 6.1.3.2 | Always. |
| "The BFF SHOULD enable the SameSite=Strict flag for its cookies." | RFC 10017, 6.1.3.2 | The session cookie is `Strict`. The sign-in cookie is `Lax`: see "The two cookies". |
| "The BFF SHOULD set its cookie path to /." | RFC 10017, 6.1.3.2 | Always. |
| "The BFF SHOULD NOT set the Domain attribute for cookies." | RFC 10017, 6.1.3.2 | Never set. |
| "The BFF SHOULD start the name of its cookie with a prefix […], for example, by using the __Host-Http- prefix" | RFC 10017, 6.1.3.2 | Both names start with `__Host-Http-`. |
| "when using client-side sessions that contain access tokens […], the BFF SHOULD encrypt its cookie contents" | RFC 10017, 6.1.3.2 | The cookie is encrypted and signed. It holds a refresh token and no access token. |
| "The BFF MUST implement a proper CSRF defense." | RFC 10017, 6.1.3.3 | `SameSite=Strict`, then the `Origin` and `Sec-Fetch-Site` of every write. |
| "when the BFF learns that a refresh token for an active session is no longer valid, it also makes sense to invalidate the session" | RFC 10017, 6.1.2.2 | A refused refresh ends the session. |
| Tokens "shall only be accessible for the backend" | ASVS 10.1.1 | No route answers with a token. The cookie's content is encrypted. |
| The `state`, `nonce` and PKCE verifier "are securely bound to both the client and the user agent session" | ASVS 10.1.2, 10.2.1, 10.5.1 | They live in the sealed sign-in cookie of the browser that started the sign-in. |
| The client rejects metadata whose issuer "does not exactly match the pre-configured issuer URL" | ASVS 10.5.3 | Checked before a sign-in, at the callback and before the keys of a bearer. |
| The ID token's `aud` "is equal to the 'client_id'" | ASVS 10.5.4 | Authlib checks it, with the signature, `iss`, `exp` and `nonce`. |
| The resource server "only accepts access tokens that are intended for use with that service (audience)" | ASVS 10.3.1 | A bearer's `aud` holds the provider's `audience`. An ID token is refused. |
| The user is identified by claims that "cannot be reassigned": "'iss' and 'sub'" | ASVS 10.3.3, 10.5.2 | A principal is its issuer and its subject. |
| Cookies use `Secure` and the `__Host-` prefix | ASVS 3.3.1, 3.3.3 | As above. |
| A session cookie has `HttpOnly`, and its value travels in `Set-Cookie` alone | ASVS 3.3.4 | As above. No route answers with the value. |
| A cookie stays under 4096 bytes | ASVS 3.3.5 | A session that does not fit drops its refresh token, and logs it. |
| A new session token on authentication | ASVS 7.2.4 | Each sign-in seals a new cookie. |
| "an absolute maximum session lifetime" | ASVS 7.3.2 | `session_hours`, counted from the sign-in. A recheck never extends it. |
| Sessions end "when a user account is disabled or deleted" | ASVS 7.4.2 | At the next recheck, within `recheck_minutes`. |
| A logout "disallows any further use of the session" | ASVS 7.4.1 | The cookie is cleared and the refresh token revoked. A copy ends at its next recheck. |

Open against ASVS:

- **7.3.1, an inactivity timeout.** The package has none. The provider's idle time for a
  refresh token stands in for it.
- **7.4.5, an administrator ends a session.** The provider's console does it. It takes effect
  at the next recheck.

The requirements are quoted from [RFC 10017](https://www.rfc-editor.org/rfc/rfc10017.html) and from
ASVS 5.0, chapters
[V3](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x12-V3-Web-Frontend-Security.md),
[V7](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x16-V7-Session-Management.md) and
[V10](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x19-V10-OAuth-and-OIDC.md).

## What the package holds

| part | holds | library |
|---|---|---|
| `Config`, `Provider`, `load_config` | the providers, the public URL, the policy file, the session | standard library |
| the browser's sign-in | discovery, the authorization code flow, the ID token, the refresh | Authlib |
| the cookies | encryption and signature, with no server state | cryptography (Fernet) |
| the bearer check | the signature, `iss`, `aud`, `exp`, `nbf`, `iat`; the provider's keys, cached | PyJWT, cryptography, httpx2 |
| `Policy` | the roles and permissions of the policy file | Casbin (pycasbin) |
| `require`, `signed_in` | the decision of a permission, as a FastAPI dependency | FastAPI |
| the checks on a request | where a write comes from, before it is routed | Starlette |
| `oneberth_access.testing` | a stand-in provider for an application's tests | httpx2, PyJWT |

- The package hand-writes no cryptography and no step of the OpenID Connect flow.
- `cryptography` comes from the Python Cryptographic Authority, httpx2 from the Pydantic
  organisation, and Casbin from the Apache incubator. Authlib, PyJWT, FastAPI and Starlette
  are community projects.

## What an application writes

```python
from fastapi import Depends, FastAPI
from oneberth_access import Access, Principal, require, signed_in

app = FastAPI()
Access.from_file("access.toml").install(app)


@app.get("/orders", dependencies=[Depends(require("orders", "read"))])
async def list_orders(): ...


@app.post("/orders")
async def add_order(who: Principal = Depends(require("orders", "write"))): ...


@app.get("/profile")
async def profile(who: Principal = Depends(signed_in)): ...
```

- `Access.install(app)` adds the checks on a request, the cookies and the `/auth` routes.
- `require(resource, action)` returns the `Principal`. It answers 401 without one, and 403
  when no role of theirs allows the action.
- `signed_in` returns the `Principal`, with no permission asked.
- A route without either is open to everyone.
- The application checks ownership itself, such as whose order this is. It has the
  principal's `issuer` and `subject` for it.
- The application decides a permission on one object itself, with the same policy.
  `access.policy.allows(principal.roles, "orders/42", "write")` asks it about a resource the
  application names. The policy file then holds a line for that resource.

## The policy file

The policy file is a [Casbin](https://casbin.apache.org/) policy for one RBAC model,
[`model.conf`](../../python/oneberth-access/src/oneberth_access/model.conf). Every
application shares the model, in every language.

```
# What each role may do.
p, viewer, orders, read
p, editor, orders, write
p, admin, *, *

# An editor also holds what a viewer holds.
g, editor, viewer

# A group of the identity provider holds a role.
g, orders-viewers, viewer
g, Sales (EMEA) Team, editor
```

- `p, role, resource, action` gives a role one permission.
- `g, member, role` gives a role, or a group of the provider, every permission of another role.
- `*` in a `p` rule stands for every resource, or for every action. A role is never `*`.
- A name matches exactly, upper and lower case included.
- A caller is allowed when one of their roles holds the permission, directly or through `g` rules.
- A role the file does not name gives nothing. A principal's `roles` lists the named ones alone.
- A token's group `admin` matches the policy's role `admin`. A prefix keeps them apart, such
  as `orders-` for the groups of one application.

The package reads the file itself, once, at start. It is stricter than Casbin's own reader.

- A line is split on commas, and each name is trimmed. A name holds any printing character
  but a comma, so `Sales (EMEA) Team` and `/finance/approvers` are names.
- A comment takes a line of its own, and starts with `#`.
- A line of another shape stops the application, with the file and the line number. Casbin
  skips such a line, and a skipped line is a permission that goes missing in silence.
- A character that does not print stops the application. A line ends at a newline alone, so
  a rule cannot hide after a Unicode line separator inside a comment.
- A chain of more than nine `g` rules stops the application. Casbin follows a chain that far,
  and then answers no.
- A change to the file needs a restart.

[`conformance/`](../../python/oneberth-access/conformance) holds a policy and a table of
expected answers. A library in another language reads the file by these rules, and gives the
same answers.

## Sign-in in the browser

- `GET /auth/login/{provider}` starts the authorization code flow with PKCE (S256), `state`
  and `nonce`. It answers with a redirect to the provider.
- The redirect URI is `{public_url}/auth/callback/{provider}`. It comes from the
  configuration, never from the `Host` header.
- `GET /auth/callback/{provider}` swaps the code for tokens, with the client secret and the
  PKCE verifier.
- Authlib verifies the ID token: its signature against the provider's keys, and its `iss`,
  `aud`, `exp` and `nonce`.
- An ID token signed with `none` or a shared secret is refused. An empty `sub` is refused.
- The provider's metadata names the configured issuer, or the sign-in stops.
- `return_to` is a path of this origin. Anything else, a URL of another site or `//host`
  included, returns to `/`.
- A failed sign-in answers 400 and creates no session.
- A callback works once, in the browser that started the sign-in.

## The two cookies

| cookie | holds | `SameSite` | life |
|---|---|---|---|
| `__Host-Http-oneberth_access` | the session | `Strict` | until the session's end |
| `__Host-Http-oneberth_access_login` | a pending sign-in: `state`, `nonce`, the PKCE verifier, `return_to` | `Lax` | ten minutes, and cleared by the callback |

- Both are `HttpOnly`, `Secure`, with `Path=/` and no `Domain`.
- Both are sealed with Fernet: encrypted, then signed. The browser cannot read or change them.
- The key is derived from the session secret. A secret has 32 characters or more.
- The sign-in cookie is `Lax` because the provider sends the browser back from another site.
  A `Strict` cookie would not arrive at the callback. It holds no session.
- A `Strict` session cookie is not sent on a navigation from another site. The page loads
  without it, and the page's own requests carry it.
- A loopback origin over `http` drops the prefix and `Secure`, and ends each name with the
  port. Browsers share cookies across the ports of one host.

## The session

- The session cookie holds the provider, the subject, the name, the email, the roles, the
  refresh token and two times: the last recheck and the session's end.
- The server keeps nothing. Any instance of the application opens the cookie.
- A session ends `session_hours` after the sign-in, 8 by default. A recheck never extends it.
- The roles are those of the ID token. The provider puts them there: see "Provider notes".

### The recheck

RFC 10017 says how a cookie-only session stays under control:

> Since the cookie-based session is only used to obtain a user's tokens, all control and
> revocation properties follow from the use of access tokens and refresh tokens.
> — [section 6.1.2.3](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.2.3)

- A session older than `recheck_minutes`, 5 by default, is rechecked on its next request.
- The recheck is the refresh token grant, with the client secret.
- A new ID token brings the roles and the name the provider gives now.
- A refusal by the provider ends the session: a disabled person, a sign-out at the provider.
- An ID token for another subject, or one that fails a check, ends the session.
- A provider out of reach leaves the session as it is. It is asked again ten seconds later.
- The requests of one page arrive together. One of them asks the provider, and the others
  take its answer. A request with the cookie of before the recheck takes that answer for a minute.
- A provider that rotates refresh tokens needs a grace period for the old one, where the
  application runs as several processes.
- A sign-in without a refresh token gives a session that is never rechecked. It lasts
  `session_hours`, with the roles of the sign-in.
- A session that does not fit a cookie is kept without its refresh token, and a warning is logged.

### Sign-out

- `POST /auth/logout` clears the cookie and answers 204.
- It revokes the refresh token at the provider's revocation endpoint
  ([RFC 7009](https://www.rfc-editor.org/rfc/rfc7009.html)). A copy of the cookie then ends at
  its next recheck.
- A provider without that endpoint, or out of reach, leaves a copy its remaining minutes.
- It signs nobody out of the provider's own session.

## Bearer tokens

A service or a CLI sends an access token of the provider:
`Authorization: Bearer <token>` ([RFC 6750](https://www.rfc-editor.org/rfc/rfc6750.html)).

- The token's `iss` picks the provider. A provider without an `audience` accepts no bearer.
- The algorithm is asymmetric: RS, PS, ES or EdDSA. `none` and HS are refused before any key
  is fetched.
- The signature is checked against the provider's keys. The keys' address comes from discovery.
- `iss` equals the provider's issuer, and `aud` holds its audience. That refuses an ID token,
  whose audience is the client.
- `exp`, `iss`, `aud` and `sub` are required. `exp`, `nbf` and `iat` allow 30 seconds of
  clock difference.
- An RSA key under 2048 bits is refused.
- A token names a service when its `sub` equals its `cid`, `client_id` or `azp`, or when its
  `preferred_username` starts with `service-account-`. Any other token names a person.

The provider's keys:

- The provider is asked for nothing until the first bearer arrives.
- The keys are trusted for five minutes. A token whose key is in hand never waits.
- An unknown key ID fetches the keys again, at most once in 30 seconds. A rotated key is
  therefore accepted within 30 seconds, and forged key IDs cannot flood the provider.
- One request at a time asks the provider. A whole fetch has five seconds, and reads no more
  than a megabyte. It follows no redirect.
- A provider that fails is left alone for ten seconds.
- An `https` issuer never gets its keys over `http`.
- A wrong answer from the provider is an outage, never a crash.

## What a caller gets

Every refusal is `{"error": …, "detail": …}`.

| case | status | `error` | header |
|---|---|---|---|
| no session and no bearer | 401 | `Unauthenticated` | `WWW-Authenticate: Bearer` |
| a refused bearer | 401 | `Unauthenticated` | `WWW-Authenticate: Bearer error="invalid_token", error_description="token has expired"` |
| no role allows the action | 403 | `Forbidden` | `WWW-Authenticate: Bearer error="insufficient_scope"` |
| a write that names another origin | 403 | `CrossOrigin` | |
| a bearer and the session cookie together | 400 | `TwoCredentials` | |
| a failed sign-in | 400 | `SignInFailed` | |
| a bearer whose keys are out of reach | 503 | `ProviderUnavailable` | `Retry-After: 10` |
| a sign-in while the provider is out of reach | 503 | `ProviderUnavailable` | |

- The description of a refused bearer is one of a fixed list. It never quotes the token.
- No log holds a token or a cookie.

## Checks on a request

They run before routing, so a refused write never reaches a handler.

> Fetch Metadata request headers provide extra information about the context from which an
> HTTP request was made. Servers can use these headers — most importantly `Sec-Fetch-Site` —
> as a lightweight and reliable method to block obvious cross-site requests.
> — [OWASP Cross-Site Request Forgery Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)

> Because some legacy browsers do not send `Sec-Fetch-*` headers, a fallback to standard
> origin verification headers **is a mandatory requirement** for any Fetch Metadata
> implementation.
> — the same cheat sheet

- A write is any method but GET, HEAD and OPTIONS. Those three change nothing in an application.
- A write with the session cookie has an `Origin` equal to `public_url`. A missing `Origin`
  is refused.
- Its `Sec-Fetch-Site`, when present, is `same-origin`.
- `SameSite=Strict` already keeps the cookie off a request from another site. RFC 10017 says
  why that is not enough alone:

> This defense is adequate if the BFF is never considered to be same site with any other
> applications. However, it falls short when the BFF is hosted alongside other applications
> within the same site […].
> — [section 6.1.3.3.1](https://www.rfc-editor.org/rfc/rfc10017.html#section-6.1.3.3.1)

- A write with a bearer skips these checks. A browser sends no bearer of its own accord.
- A request with both a bearer and the cookie is refused.
- `public_url` is an origin. It has no path.

## Routes

| route | purpose |
|---|---|
| `GET /auth/session` | who is asking, what they may do, the providers; never a 401 |
| `GET /auth/login/{provider}`, `GET /auth/callback/{provider}` | a sign-in through a provider |
| `POST /auth/logout` | ends the session |

`GET /auth/session` answers:

```json
{
  "principal": {"subject": "00u1", "issuer": "https://…", "name": "Ada", "email": "ada@example.com",
                "kind": "person", "roles": ["orders-editors"]},
  "permissions": [{"resource": "orders", "action": "read"}, {"resource": "orders", "action": "write"}],
  "providers": [{"id": "okta", "title": "Okta", "login": "/auth/login/okta"}],
  "local": false
}
```

- The interface reads it once when it loads, and shows a sign-in link for each provider.
- `permissions` lists what the policy file gives the caller, as the file writes it. A `*`
  stands as it is. The interface hides what the caller may not do; the routes still decide.
- The interface needs no OpenID Connect library.
- `@oneberth/ui` reads this answer ([shell.md](shell.md), "The account").

## Local mode

Local mode runs an application with no provider, for development.

- `local_roles` lists the roles every request holds. Nobody signs in, and no cookie is set.
- The policy file still decides. A developer tries the application as a viewer, then as an editor.
- `local_roles` goes with no provider, and with a loopback `public_url`. Anything else stops
  the application.
- A role the policy file does not name stops the application.
- The application logs a warning at start.
- A request whose `Host` is not `public_url`'s is refused. A page of another site cannot reach
  the application through a host name of its own.
- A write that names another origin is refused. A program that names none, such as `curl`,
  passes.

## Configuration

An application reads one TOML file, or builds `Config` and `Provider` in code. A secret is
given as the name of an environment variable. Unknown keys are errors.

```toml
public_url = "https://orders.example.com"
policy = "policy.csv"                       # beside this file
session_secret_env = "ORDERS_SESSION_SECRET"
session_hours = 8
recheck_minutes = 5

[providers.okta]
title = "Okta"
issuer = "https://example.okta.com/oauth2/aus1"
client_id = "0oa1"
client_secret_env = "ORDERS_OKTA_SECRET"
audience = "api://orders"
roles_claim = ["groups"]
scopes = ["openid", "profile", "email", "groups", "offline_access"]

[providers.keycloak]
issuer = "https://keycloak.example.com/realms/apps"
client_id = "orders"
client_secret_env = "ORDERS_KEYCLOAK_SECRET"
audience = "orders-api"
roles_claim = ["groups", "realm_access.roles", "resource_access.{client_id}.roles"]
```

- An application changes its provider by changing this file, and no code.
- `client_id` with a client secret signs people in. `audience` accepts bearers. A provider
  has one of the two, or both.
- `roles_claim` says where the token keeps the roles: dotted paths, merged. A path may name
  `{client_id}`. A claim whose name holds dots, such as a URL, is found whole.
- `public_url` and each issuer are `https`. `http` is for a loopback host alone.
- Two providers differ by id and by issuer.
- Each provider registers the redirect URI `{public_url}/auth/callback/{provider}`.
- A wrong setting stops the application at start, and the error names the setting.

## What the provider holds

The package leaves these to the provider.

| need | how the provider meets it |
|---|---|
| who may sign in | the assignment of people and groups to the application |
| who holds which role | groups, or realm and client roles |
| service tokens | the client credentials grant, one client per service |
| tokens for a CLI | the device authorization grant |
| ending a person's sessions | the provider's console; it holds at the next recheck |
| sign-out everywhere | the provider's own sessions |

## Provider notes

### Okta

These notes follow Okta's documentation. No test has run against an Okta org yet.

- A custom authorization server issues the tokens: `…/oauth2/<id>`, or `…/oauth2/default`.
  The org authorization server cannot set the audience of an access token.
- The application is a web application with a client secret, and the authorization code and
  refresh token grants.
- The authorization server's audience is the `audience`, such as `api://orders`.
- A groups claim with a filter adds the application's groups to the ID token and to the access
  token. `roles_claim` names it.
- The scope `offline_access` asks for the refresh token. Without it, a session is never rechecked.
- A service is an API services application with the client credentials grant and a custom scope.
- A service's token holds no groups. It holds its scopes in `scp` and its client id in `cid`.
  `roles_claim` names one of them beside `groups`, and the policy file gives that scope or
  that client id a role: `g, orders.sync, editor`.
- The issuer is the authorization server's, with no trailing slash.

### Keycloak

- The issuer is `https://<host>/realms/<realm>`.
- The application is a client with client authentication on and the standard flow.
- A group membership mapper with "Full group path" off and "Add to ID token" on puts the groups
  in the ID token. `roles_claim` names its claim.
- Realm and client roles are the other way: `realm_access.roles` and
  `resource_access.<client>.roles`. Their mapper's "Add to ID token" is on, for the browser's
  sign-in.
- The code flow gives a refresh token by default. It dies with the person's session at Keycloak.
- An audience mapper adds the `audience` to the access tokens of a service's client.
- A service is a client with service accounts on. Its roles are those of its service account.

## Testing

- `oneberth_access.testing.StandInProvider` serves discovery, the keys, the token endpoint
  and revocation over an `httpx2` transport. It signs real tokens with a key it generates.
- `sign_in(client, idp, groups=[…])` signs a test client in, as a browser would.
- `change` and `end_sessions` play the provider changing a person's groups, or ending their sessions.
- `access_token` signs a bearer, and `add_service` registers a client for the client
  credentials grant.
- `Access(..., transport=…)` sends the package's requests to the stand-in. `clock` moves the
  time of a session.
- The tests marked `docker` run against a real Keycloak: a person signs in at Keycloak's own
  page, the session is rechecked, a sign-out reaches Keycloak, and a service sends a token.
- No test has run against an Okta org yet.

## Limits

- A WebSocket connection is not checked. `require` serves HTTP routes.
- `require` names a resource by a fixed name. A rule about one object stays in the
  application, which asks the policy itself.
- A bearer is a signed JWT. Opaque tokens and token introspection are out.
- A bearer stays valid until it expires. Short access-token lifetimes keep that short.
- One session secret is in use at a time. A new secret signs everybody out.

## Details likely to change

- The cookies' names, the route paths and the names of the configuration keys.
- The claims that say a token names a service.
- The shape of `GET /auth/session`.

## Open

- Sign-out at the provider (RP-initiated logout).
- An inactivity timeout.
- A Kotlin library that reads the same policy file and passes the conformance table.
- A run against an Okta org.

## Sources

- IETF, [RFC 10017, BCP 212: OAuth 2.0 for Browser-Based Applications](https://www.rfc-editor.org/rfc/rfc10017.html),
  A. Parecki, P. De Ryck, D. Waite, August 2026.
- IETF, [RFC 9700, BCP 240: Best Current Practice for OAuth 2.0 Security](https://www.rfc-editor.org/rfc/rfc9700.html).
- IETF, [RFC 7636: Proof Key for Code Exchange](https://www.rfc-editor.org/rfc/rfc7636.html),
  [RFC 6750: Bearer Token Usage](https://www.rfc-editor.org/rfc/rfc6750.html),
  [RFC 7009: Token Revocation](https://www.rfc-editor.org/rfc/rfc7009.html).
- OpenID Foundation, [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html).
- OWASP, [Application Security Verification Standard 5.0](https://github.com/OWASP/ASVS/tree/v5.0.0/5.0/en),
  chapters V3, V7 and V10. Licensed CC BY-SA 4.0.
- OWASP Cheat Sheet Series: [Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
  [HTML5 Security](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html),
  [Cross-Site Request Forgery Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).
  Licensed CC BY-SA 4.0.

The quotations were read from those documents on 2026-11-28.
