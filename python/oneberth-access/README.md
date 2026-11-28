# oneberth-access

Sign-in, sessions and roles for a FastAPI application, against an OpenID Connect
provider such as Okta or Keycloak.

- The backend signs people in, as [RFC 10017](https://www.rfc-editor.org/rfc/rfc10017.html)
  recommends. The browser holds a sealed cookie, and no token reaches a script in the page.
- A Casbin policy file says what each role may do.
- The provider issues every token, and the package keeps no store.

```python
from fastapi import Depends, FastAPI
from oneberth_access import Access, require

app = FastAPI()
Access.from_file("access.toml").install(app)


@app.get("/orders", dependencies=[Depends(require("orders", "read"))])
async def list_orders(): ...
```

The spec is in the repository, under
[docs/specs/access.md](https://github.com/the-guish/oneberth/blob/main/docs/specs/access.md).
It holds the configuration, the policy file, the provider notes for Okta and Keycloak, and
the requirements of the IETF and of OWASP that the package follows.
