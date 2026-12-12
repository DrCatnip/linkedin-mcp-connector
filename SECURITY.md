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

## Production image clearance

The [Stage 9.5 tracker](STAGE9_5_PROGRESS.md) describes the reviewed
production image bases and native audit evidence. CI records all findings
without broad exclusions. A passing smoke and scan job establishes that
the workflow ran successfully. Deployment requires the additional
security review below.

The [owner decision sheet](DEPLOYMENT_OWNER_DECISIONS.md) records the current
dispositions and conditions for clearance. Native CI records before and
after matches against one Grype database per job. It retains Go import
evidence alongside the unfiltered version-based matches for review.

1. Use the actual target architecture and record the release Git commit,
   the final application, PostgreSQL and Caddy image IDs, scanner version,
   and scanner database date. Check the current vendor advisories and
   refresh the scans before deployment.
2. Review each unique Critical and High finding across affected packages.
   Record its installed version, vendor fix or backport, affected path,
   whether it is reachable, controls and residual risk. Remediate
   reachable findings with a supported upgrade where available. Record
   evidence for findings judged inapplicable, with an advisory and
   package version for any backport.
3. Require owner approval before deployment. Each proposed exception
   names the CVE and image, confirms technical justification and
   compensating controls, and expires on a specific review date. Review
   the exact images again after any rebuild, digest change, new applicable
   advisory or expiry. No standing exceptions are granted.
4. Keep the approval record operator-controlled and outside the checkout.
   Set `PUBLISHER_IMAGE_CLEARANCE_FILE` to its absolute path. The
   production wrapper checks an approval reference, a future UTC expiry
   and all three local image configuration IDs before database startup,
   migration or application startup. It checks the running database image
   before migrating. Docker administrators must use the wrapper and keep
   the approval file, release assets and Docker access restricted.

The clearance file is a JSON object with `approval_reference` (the actual
owner decision and associated review reference), `expires_at_utc` (UTC
`YYYY-MM-DDTHH:MM:SSZ`), and an `images` object with keys `application`,
`postgresql` and `caddy`. Each value is the exact `sha256:...` Docker
image ID from the verified native audit and local `docker image inspect`.
Docker can report the index digest for a pulled multi-architecture image.
Verify the VM architecture against the native review. An unsigned local
record relies on the operator and host access controls. Keep it outside
Git and omit credentials.

[OAuth Security BCP](https://www.rfc-editor.org/rfc/rfc9700) ·
[MCP authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization) ·
[OAuth token revocation](https://www.rfc-editor.org/rfc/rfc7009) ·
[OpenAI OAuth guidance](https://developers.openai.com/plugins/build/auth)

## Browser interface

The production bundle contains no runtime credentials or environment configuration. Only the theme preference is kept in browser storage. Form content stays in the document until submission. Existing cookies, CSRF validation, rate limits, server-side approval, ownership, entitlements and submission identifiers remain authoritative. The HTML rate-limit response preserves status and retry headers. Other clients retain the JSON error.

Keep the nonce-only script policy. Jinja autoescapes data. The shell trusts only existing server-constructed escaped fragments. Never mark raw member text or provider fields as trusted. Browser previews use textContent. Keep synthetic captures, local profiles, test results, installed packages, and temporary server state outside releases. Review the npm lock and static notices with each upgrade. Re-run the full image clearance procedure on any runtime image change.

The LinkedIn consent page permits the exact LinkedIn authorization endpoint in `form-action` because Chromium checks that directive on the redirect from the consent POST. Other pages retain same-origin form submissions. The consent POST still requires CSRF validation, and the OAuth callback still validates the state and initiating session.
