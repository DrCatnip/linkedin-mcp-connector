# Remote MCP

The remote endpoint uses the installed Python MCP SDK on stateless Streamable
HTTP. Its Uvicorn process serves the protocol and adapts the existing Flask
dashboard through a bounded WSGI thread pool. The deployment keeps one web
container and the existing scheduling worker. With remote MCP disabled, the
web container runs Gunicorn as before. The local stdio entry point remains
available. [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) · [Python SDK](https://py.sdk.modelcontextprotocol.io/v2/migration/)

## Authorization and approvals

- `/mcp` returns a bearer challenge for unauthenticated traffic. The
  resource description is at `/.well-known/oauth-protected-resource/mcp`
  and authorization metadata is at `/.well-known/oauth-authorization-server`.
- Register one predefined client per deployment, using the exact redirect URI
  supplied by the host. The server supports public clients using PKCE and
  confidential clients using `client_secret_post`. For ChatGPT, configure
  the exact supported ChatGPT metadata-document client ID and matching
  redirect from the MCP connection settings. The server pins these values
  locally. Dynamic client registration and signed client assertions are
  unavailable. Verify the workspace's actual authentication mode live.
- OAuth uses authorization code with PKCE S256 and a browser consent screen.
  The client preserves its state and verifies it on return. The server binds
  a code to the issuer, resource, client, redirect URI and PKCE challenge.
  Code exchange consumes the two-minute code atomically. Access tokens are
  opaque, stored as SHA-256 digests and valid for up to 30 minutes. Stage 9
  also issues hashed rotating refresh tokens with seven-day inactivity and
  30-day absolute limits by default. Replay revokes the family and associated
  approvals. Renew consent after a terminal refresh error or a lost rotation
  response. Client compatibility is still a live verification requirement.
  If a client loses a successful response, replaying the old refresh token
  revokes the entire family. Serialize refresh requests and restart consent
  when recovery yields `invalid_grant`.
- `linkedin:read` is required for tools. `linkedin:write` also permits
  requesting a browser approval. The browser requires an authenticated SaaS
  session, Flask CSRF protection, and an explicit confirmation. The approval
  covers the exact action, account, text, and scheduling details. An edit
  or cancellation must still match the selected schedule at execution time.
- Use the same UUIDv4 submission ID when retrying an MCP request. A separate,
  server-generated UUID identifies the approval. Publication and scheduling
  use the original UUID for durable deduplication. Approval metadata is
  eligible for cleanup after 30 days. New OAuth requests trigger bounded
  cleanup, and each user can start up to 30 new approvals per hour. Payloads
  are cleared on claim, revocation, or expiry cleanup.
  If the browser action stops after consumption, use the dashboard to
  check history before starting a fresh action. Check LinkedIn itself if
  the outcome is uncertain.
- Use **Dashboard → Manage ChatGPT and MCP access → Revoke MCP access** to
  clear the signed-in user's grants and invalidate pending approvals.
  Revocation and approval consumption are serialized per SaaS user. If
  consumption wins, the action may proceed through the existing dispatch
  checks. Revocation and cancellation cannot recall an already-authorized request.
  MCP clients never receive stored LinkedIn credentials. A bound OAuth client
  can revoke an individual family at `POST /revoke`. LinkedIn connection
  expiry requires an independent browser reconnection to LinkedIn.

The SDK handles the OAuth protocol and the MCP transport. The application
supplies storage, host/client constraints, OAuth metadata, and the browser
authorization decisions. The service enforces request size and time limits,
exact Host and Origin checks, and both burst and database-backed limits. IP limiting
assumes requests arrive through the configured trusted proxy.
[MCP authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) ·
[OAuth security BCP](https://www.rfc-editor.org/rfc/rfc9700.html) ·
[Protected resource metadata](https://www.rfc-editor.org/rfc/rfc9728.html) ·
[Authorization server metadata](https://www.rfc-editor.org/rfc/rfc8414.html) ·
[PKCE](https://www.rfc-editor.org/rfc/rfc7636.html)

## Tools

| Tool | Effect |
| --- | --- |
| `get_account_status` | List your connected accounts and their IDs. |
| `preview_linkedin_post` | Validate the given text and show a preview. |
| `publish_linkedin_post` | Prepare immediate publication for browser approval. |
| `schedule_linkedin_post` | Prepare a schedule from local wall time and an IANA zone. |
| `list_scheduled_posts` | List upcoming posts, up to the requested limit. |
| `edit_scheduled_post` | Prepare changes to a selected schedule for browser approval. |
| `cancel_scheduled_post` | Prepare cancellation before dispatch authorization. |
| `get_post_history` | Return recent records, bounded to 50. |
| `get_post_status` | Find a particular record you own. |
| `get_dashboard_url` | Open the existing dashboard. |

Consequential tools return a first-party approval link. A successful approval
returns to the dashboard, which reports publication outcomes and exposes post
IDs for status lookups. Tool metadata describes read-only, destructive and
open-world behavior. The dashboard enforces approval even if the host
allows a tool call without its own prompt.

## Safe local demonstration

Run in the project environment from PowerShell:

```powershell
.\.venv\Scripts\python.exe -B verify_tests.py --demo-mcp
```

The demonstration uses a disposable Alembic-upgraded SQLite database,
synthetic SaaS logins, the real ASGI protocol through an in-process HTTP
client, and mocked publication. It exercises authorization, initialization,
discovery, preview, browser confirmation, publishing, scheduling, cancellation,
history, cross-user access, and revocation. It blocks real outbound requests.
Use `verify_tests.py` for the complete SQLite suite and `verify_tests.py --postgres`
with the disposable CI-style PostgreSQL fixture documented in DEPLOYMENT.md.

## Production and ChatGPT

1. When Oracle capacity, cost and provisioning are approved, deploy the
   validated HTTPS stack. Run the usual backup, migration and grant steps.
   SQLite head is `0005_remote_mcp`, and PostgreSQL head is `0002_pg_remote_mcp`.
2. Set `REMOTE_MCP_ORIGIN` to the exact public HTTPS origin, without a trailing
   slash. Set the predefined `REMOTE_MCP_CLIENT_ID` and exact
   `REMOTE_MCP_REDIRECT_URI`. For a confidential client, supply
   `REMOTE_MCP_CLIENT_SECRET` privately. Leave `REMOTE_MCP_PUBLIC=false` while
   testing within the setup allowlist.
3. Once explicitly approved, `REMOTE_MCP_PUBLIC=true` permits access from
   outside the setup allowlist to the protocol, discovery, and OAuth entry
   endpoints. Browser login, consent and approval routes remain subject to the
   existing setup allowlist. Any wider browser access requires a separate
   deployment decision.
4. In ChatGPT on the web, open **Plugins → Add custom MCP server**, enter the
   stable HTTPS URL ending in `/mcp`, and select OAuth with the compatible
   predefined client registration and the callback shown for the connection.
   Workspace controls may require an administrator to enable custom plugins.
   Verify read-only discovery first, then complete approved test flows.
5. A ChatGPT widget is optional. The first-party approval page provides the
   review interface. Public distribution is separate and requires a stable
   server, verified publisher and submission/review. Confirm supported
   registration mode, privacy disclosures, workspace permissions and tool
   approval rules before submitting.

For a future public submission, include `authorizationUrl`, `tokenUrl`,
`client.mode: provided`, the registered client ID, and the applicable token
authentication method in the submission configuration. Register the exact
callback shown by the portal and enter any secret through the portal.
The public domain challenge can be configured after approval.

[ChatGPT custom MCP setup](https://developers.openai.com/api/docs/guides/custom-mcp-server) ·
[OpenAI OAuth requirements](https://developers.openai.com/plugins/build/auth) ·
[Tool metadata](https://developers.openai.com/plugins/reference) ·
[Public submission](https://developers.openai.com/plugins/deploy/submission)

## Operations

- A 401 should include the resource metadata link. Verify the externally
  visible HTTPS origin, exact callback, resource parameter and PKCE before
  changing credentials. A 403 with an Origin header indicates a host-origin
  mismatch. An insufficient-scope tool reply includes the OAuth challenge so
  the host can obtain write permission through user consent.
- Both migrations are additive; downgrading removes MCP authorization and
  approval state while preserving users, connections and posts. Old database
  backups can contain token digests and pending approvals. Before re-enabling
  MCP after a production restoration, revoke restored OAuth state and clear
  pending authorization codes. Keep backups encrypted and out of the web root.
- One Uvicorn process and a small thread pool share the existing PostgreSQL
  pool. There is no new container or paid service. Size and measure the full
  stack on the proposed Oracle VM before widening access.
