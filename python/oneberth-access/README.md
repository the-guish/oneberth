# oneberth-access

Sign-in with OpenID Connect, and the session, for a FastAPI application. The
identity provider is Okta, Keycloak or another OpenID Connect provider.

- The backend signs people in, as [RFC 10017](https://www.rfc-editor.org/rfc/rfc10017.html)
  recommends. The browser holds a sealed cookie, and no token reaches a script in the page.
- The identity provider issues every token. The package keeps no store.

```python
from typing import Annotated

from fastapi import Depends, FastAPI
from oneberth_access import Access, Principal, signed_in

app = FastAPI()
Access.from_file("oneberth.toml").install(app)


@app.get("/me")
async def me(who: Annotated[Principal, Depends(signed_in)]) -> str:
    return who.name
```

`install` adds `GET /auth/session`, `GET /auth/login?return_to=…`, `GET /auth/callback`
and `POST /auth/logout`. The identity provider sends the browser back to
`{public_url}/auth/callback`.

## The configuration file

```toml
public_url = "http://localhost:8010"
session_secret_env = "TODO_SESSION_SECRET"
session_hours = 8        # optional
recheck_minutes = 5      # optional

[identity_provider]
issuer = "http://localhost:8080/realms/examples"
client_id = "todo"
client_secret_env = "TODO_CLIENT_SECRET"
groups_claim = "groups"                    # optional
scopes = ["openid", "profile", "email"]    # optional
```

- A secret is the name of an environment variable. The session secret holds 32 characters
  or more.
- `groups_claim` is a dotted path in the ID token. The principal holds the strings found
  there as its groups.
- A session lasts `session_hours` at most. The identity provider confirms it again every
  `recheck_minutes`.
- An unknown key stops the application. Moving from Okta to Keycloak changes the
  `[identity_provider]` table alone.
