# oneberth-oidc: sign-in and roles against a provider

`oneberth-oidc` is a thin Python package. An application signs people and services in
against an external OpenID Connect provider, such as Okta or Keycloak, and checks roles
with it. The provider issues every token. The package keeps no store.

It sits beside the `oneberth` library and depends on none of it. neorc and Robinauts move
onto it in later steps.

## Words

- **Provider**: an OpenID Connect issuer: an Okta authorization server, a Keycloak realm.
- **Principal**: who is asking: a person or a service, with a subject, a name, a verified
  email, roles and the token's claims.
- **Role map**: the permissions of each role, as an application declares them.
- **Grant**: a role the provider gives a principal, for every resource or for one.
- **Component**: what an application hands to a host: a name, a router, a role map and a
  lifespan.

## What the package holds

| part | holds | library |
|---|---|---|
| `Provider`, `Config`, `read_config` | the providers, the public URL, the session's key and hours | standard library |
| the browser's sign-in | discovery, the authorization code flow, the ID token | Authlib |
| the session | a signed cookie, with no server state | Starlette's `SessionMiddleware`, itsdangerous |
| the bearer check | the signature, `iss`, `aud`, `exp`, `nbf`, `iat`; the JWKS, cached | PyJWT, cryptography |
| `RoleMap`, `require` | the decision of a permission, as a FastAPI dependency | FastAPI |
| `RequestChecks` | the checks on a request, ported from `oneberth.web` | Starlette |
| `Component` | the contract of an application with its host | FastAPI |
| `oneberth_oidc.testing` | a stand-in provider for an application's tests | httpx, PyJWT |

- The package hand-writes no cryptography and no step of the OpenID Connect flow.
- A host composes components itself. The package holds no composer.

## Sign-in in the browser

- `GET /auth/login/{provider}` starts the authorization code flow with PKCE (S256),
  `state` and `nonce`. Authlib discovers the provider from its `server_metadata_url`.
- The pending sign-in lives in the session cookie. The callback checks `state` against it.
- `GET /auth/callback/{provider}` swaps the code for tokens. The ID token's signature is
  verified against the provider's JWKS, with its `iss`, `aud`, `exp` and `nonce`.
- An ID token signed with `none` or a shared secret is refused.
- The redirect URI is `{public_url}/auth/callback/{provider}`. It comes from the
  configuration, never from the `Host` header.
- `return_to` is a path of this origin. Anything else, a URL of another site or `//host`
  included, returns to `/`.
- A failed sign-in answers 400 and creates no session.

## The session

- The session is Starlette's signed cookie. The server keeps nothing.
- The cookie holds the subject, the name, the email, the roles and the session's end.
- The cookie is signed again on each answer. Its end is therefore kept inside it, and a
  session has a fixed life of `session_hours`, 12 by default.
- A person's roles are those of the ID token at sign-in. They change at the next sign-in.
- `POST /auth/logout` ends the session in this browser. It signs nobody out at the provider.
- The cookie is `__Host-oneberth_session`: `HttpOnly`, `SameSite=Lax`, `Secure`.
  A loopback origin over `http` drops the prefix and `Secure`, and ends the name with the port.

## Bearer tokens

A worker, a CLI or a service sends an access token of the provider as a bearer.

- The token's `iss` picks the provider. A provider without an `audience` accepts no bearer.
- The signature is checked against the provider's JWKS. The JWKS uri comes from discovery.
- The JWKS is cached for five minutes. A token with an unknown `kid` fetches it again, at
  most once in 30 seconds.
- The algorithm is asymmetric: RS, PS, ES or EdDSA. `none` and HS are refused before any
  key is fetched.
- `iss` equals the provider's issuer, and `aud` holds its audience.
- `exp`, `iat`, `iss`, `sub` and `aud` are required. `exp`, `nbf` and `iat` allow 30
  seconds of clock skew.
- A token that fails any check is answered 401 with `WWW-Authenticate: Bearer`.
- A token names a service when its `sub` equals its `cid`, `client_id` or `azp`, or when
  its `preferred_username` starts with `service-account-`. Any other token names a person.

## Roles

- An application gives a role map: `{role: frozenset[permission]}`. A name starts with
  the application's name: `neorc/user`, `neorc/runs:start`.
- The provider gives the roles. A held role is `role` for every resource, or
  `role:resource` for one, such as `neorc/worker:queue-a`.
- `roles_claim` says where the token keeps them: a dotted path, or a list of paths. A
  path may name `{client_id}`. A claim whose name holds dots, such as a URL, is found whole.
- A role the map does not declare gives nothing.
- A grant for every resource holds on any resource, and on a route that names none.
- A bound grant holds on its own resource. A route whose path names that resource accepts it.
- A route that names no resource serves every resource. It refuses a bound grant.
- A route with `bound=True` acts on the resource of the caller's own grant. It accepts a
  bound grant, and the principal's `resource` names that grant's resource.
- Bound grants on two resources confine a `bound=True` route to no one resource. That
  route refuses them.
- The application checks ownership, such as whose conversation this is.

| provider | where the roles are | `roles_claim` |
|---|---|---|
| Okta | the groups claim | `"groups"` |
| Okta | a custom claim | `"neorc_roles"`, or its URL |
| Keycloak | realm roles | `"realm_access.roles"` |
| Keycloak | client roles | `"resource_access.{client_id}.roles"` |

## The dependency

```python
from oneberth_oidc import Principal, require

@router.post("/queues/{queue}/tasks")
async def push(queue: str, who: Principal = Depends(require("neorc/tasks:push", "queue"))):
    ...

@router.post("/claim")
async def claim(who: Principal = Depends(require("neorc/tasks:claim", bound=True))):
    queue = who.resource
```

- `require(permission, resource_param=None, bound=False)` returns the `Principal`.
- It reads a bearer token or the session cookie. A request with both is answered 400.
- It answers 401 without a principal, and 403 without the permission.
- `Auth.install(app)` adds the session, the checks on a request and the `/auth` routes.
  `require` fails on an application without them.

## Checks on a request

They are oneberth's ([identity.md](identity.md), "Checks on a request").

- A write is `application/json`. Any other content type is refused with 415.
- A DELETE without a body is exempt from the content type.
- A cross-site write is refused, by `Sec-Fetch-Site`.
- A write with the session cookie has `Origin` equal to `public_url`.
- A write with a bearer skips the `Origin` check.
- A request with both a bearer and the cookie is refused.
- `public_url` is an origin. It has no path.

## Routes

| route | purpose |
|---|---|
| `GET /auth/session` | who is asking, their roles, the providers; never a 401 |
| `GET /auth/login/{provider}`, `GET /auth/callback/{provider}` | a sign-in through a provider |
| `POST /auth/logout` | ends the session in this browser |

## A component

- A `Component` holds a `name`, a FastAPI `router`, its role map in `roles` and an
  optional `lifespan`.
- Its roles and their permissions start with `<name>/`.
- `RoleMap.merge` joins the maps of several components. A role is declared once.
- The host includes each router and runs each lifespan itself.

## Configuration

A host reads one TOML table, or builds `Config` and `Provider` in code. A secret is
given as the name of an environment variable. Unknown keys are errors.

```toml
public_url = "https://neorc.example.com"
session_secret_env = "NEORC_SESSION_SECRET"
session_hours = 12

[providers.okta]
title = "Okta"
issuer = "https://example.okta.com/oauth2/aus1"
client_id = "0oa1"
client_secret_env = "NEORC_OKTA_SECRET"
audience = "api://neorc"
roles_claim = "groups"
scopes = ["openid", "email", "profile", "groups"]

[providers.keycloak]
issuer = "https://keycloak.example.com/realms/apps"
client_id = "neorc"
client_secret_env = "NEORC_KEYCLOAK_SECRET"
audience = "neorc"
roles_claim = ["realm_access.roles", "resource_access.{client_id}.roles"]
```

- The session's key has 32 characters or more.
- A provider without a client secret serves bearers alone.
- Each provider registers the redirect URI `{public_url}/auth/callback/{provider}`.

## What the provider holds

The package leaves these to the provider.

| need | how the provider meets it |
|---|---|
| who may sign in, the allow list | the assignment of people and groups to the application |
| who holds which role | groups, or realm and client roles |
| service tokens | the client credentials grant, one client per service |
| personal tokens, device pairing | the device authorization grant |
| revocation | a short access-token lifetime, five to fifteen minutes |
| sign-out everywhere | the provider's own sessions |

- A revoked person keeps a browser session until its end. A short `session_hours`
  shortens that.

## Provider notes

### Okta

- A custom authorization server issues the access tokens: `…/oauth2/<id>`, or
  `…/oauth2/default`. The org authorization server cannot set the audience or a
  custom claim.
- The authorization server's audience is the application's `audience`, such as `api://neorc`.
- A groups claim with a filter adds the roles' groups to the ID token and the access token.
- A service is an API services application with the client credentials grant and a
  custom scope. An access policy rule allows the grant.
- The device authorization grant is turned on for a native application, for the CLI.
- The issuer is the authorization server's, with no trailing slash.

### Keycloak

- The issuer is `https://<host>/realms/<realm>`.
- The default `aud` of an access token is `account`. An audience mapper on a client
  scope adds the application's `audience`.
- The roles mapper puts realm roles in `realm_access.roles` and client roles in
  `resource_access.<client>.roles`. Its "Add to ID token" is on, for the browser's
  sign-in.
- A groups mapper is the other way. Its "Full group path" is off, and `roles_claim`
  names its claim.
- A service is a confidential client with service accounts on. Its roles are those of
  its service account user.
- The OAuth 2.0 device authorization grant is turned on for the CLI's client.

## Testing

- `oneberth_oidc.testing.StandInProvider` serves discovery, the JWKS and the token
  endpoint over an `httpx` transport. It signs real tokens with an RSA key it generates.
- `authorize` plays the person at the provider's page. It returns the callback URL.
- `access_token` signs a bearer, and `add_service` registers a client for the client
  credentials grant.
- `Auth(..., transport=…)` sends the package's requests to the stand-in. `clock` moves the
  session's end.

## Details likely to change

- The cookie's name, the route paths and the names of the configuration keys.
- The claims that say a token names a service.

## Open

- Sign-out at the provider.
- Roles read from the access token, or from userinfo, at the browser's sign-in.
- A session renewed with a refresh token.
