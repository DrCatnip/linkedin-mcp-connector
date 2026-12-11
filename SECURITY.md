# Social Publisher security

**Reporting contact pending owner approval.** Use the established private
project contact until the operator publishes a security reporting channel.
Send a concise description without credentials, raw payment payloads, private
posts, or other user data.

## Controls

- Browser passwords use scrypt with a 12–128 character policy for new
  passwords. Login uses generic failures and a dummy hash for unknown accounts.
  HMAC-keyed IP and account buckets reduce credential stuffing. Registration
  remains closed in production. Registration and account recovery are separate
  from ownership of an email address.
- Sessions have an absolute lifetime for new logins. Logout invalidates
  browser sessions for the account. Password change checks the current
  password and invalidates other browser sessions and MCP authorizations.
  Secure, HttpOnly, SameSite cookies, CSRF and trusted-proxy handling are
  preserved. HTML defaults include a per-response script nonce, form origin
  and frame restrictions. Inline styles support the existing templates.
- MCP requires exact client, callback, issuer and resource, an S256 PKCE
  authorization code and a bound bearer token. Refresh uses 32 random bytes
  per credential, with hashes only at rest. Rotation is serialized per user.
  Reuse of a consumed credential revokes its family, all linked access tokens
  and outstanding approvals. Parallel use of a refresh credential can
  invalidate the winner. Clients should serialize refreshes and reauthorize
  if the response is lost. Current scopes are preserved exactly.
- Defaults are 30 minutes per MCP access token, seven days of refresh inactivity,
  and a 30-day absolute lifetime. Access tokens cannot outlive their family
  lifecycle. Old access credentials remain usable until their existing expiry
  during normal refresh, allowing a pending confirmation to finish. Revocation
  through the dashboard affects all MCP authorizations for that resource. The
  bound OAuth revocation endpoint also supports individual token families.
- SQLite write transactions and PostgreSQL per-user locks protect quota,
  refresh and deletion state. Networks are called outside those transactions.
  Parameterized SQL bindings handle user input. Dynamic SQL fragments are
  limited to internal driver choices, fixed columns, and policy constants.
- Anonymous entry points and MCP have shared rate budgets. IPv4-mapped IPv6
  identities share the IPv4 bucket. Maintenance prunes rate records in
  bounded batches, and exports have row and byte limits.
- Publishing credentials can be used to send only after an atomic dispatch
  authorization. Deletion prevents subsequent authorization. A request already
  authorized may complete externally even after deletion. User-scoped history
  and export do not disclose credentials or another tenant's data.
- Webhook ingress verifies the raw HMAC and merchant. It durably records only
  the fields needed for reconciliation before acknowledgement. Asynchronous
  reads from Razorpay may retry. Verified capture, event receipt and entitlement
  update commit together. No refund or entitlement reversal is automated.

## Operational review

The production environment preserves HTTPS, host allowlisting, private
PostgreSQL networking, TLS verification, separate migration/runtime identities,
encrypted backups, and non-root app containers. Review image digests,
transitive pins/lock strategy, secret rotation, production roles, app-specific
headers and real proxy behavior for the deployment. Monitor storage, errors,
private backups and authentication rates. There is no managed WAF, volumetric
DDoS mitigation, MFA, outbound recovery email, or independent penetration test.

Bandit flags internal SQL assembly, escaped CSRF markup, placeholder/token
protocol literals, and the fixed process entrypoint. These were reviewed
  against their inputs. The local pip-audit runs reported no known findings
  in the installed Windows environment or direct dependency pins, including
  the Gunicorn pin. Scan Linux transitive dependencies and production images
  in the approved checkpoint and deployment environments.

[OAuth Security BCP](https://www.rfc-editor.org/rfc/rfc9700) ·
[MCP authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization) ·
[OAuth token revocation](https://www.rfc-editor.org/rfc/rfc7009) ·
[OpenAI OAuth guidance](https://developers.openai.com/plugins/build/auth)
