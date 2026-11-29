# References

These are the outside documents the specs follow. An earlier spec quoted them, and its
text is in pull request 13 of this repository, `docs/specs/access.md`.

## IETF

- [RFC 10017, BCP 212: OAuth 2.0 for Browser-Based Applications](https://www.rfc-editor.org/rfc/rfc10017.html).
  It ranks the ways a browser application signs in. It recommends a backend that holds the
  tokens, with a cookie in the browser.
- [RFC 9700, BCP 240: Best Current Practice for OAuth 2.0 Security](https://www.rfc-editor.org/rfc/rfc9700.html).
- [RFC 7636: Proof Key for Code Exchange](https://www.rfc-editor.org/rfc/rfc7636.html).
- [RFC 6750: Bearer Token Usage](https://www.rfc-editor.org/rfc/rfc6750.html).
- [RFC 7009: Token Revocation](https://www.rfc-editor.org/rfc/rfc7009.html).

## OpenID Foundation

- [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html).

## OWASP

- [Application Security Verification Standard 5.0](https://github.com/OWASP/ASVS/tree/v5.0.0/5.0/en),
  chapters
  [V3, Web Frontend Security](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x12-V3-Web-Frontend-Security.md),
  [V7, Session Management](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x16-V7-Session-Management.md)
  and
  [V10, OAuth and OIDC](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x19-V10-OAuth-and-OIDC.md).
- [Session Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).
- [HTML5 Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html).
- [Cross-Site Request Forgery Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).

The ASVS and the cheat sheets are licensed CC BY-SA 4.0.
