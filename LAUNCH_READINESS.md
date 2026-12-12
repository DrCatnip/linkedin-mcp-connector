# Social Publisher launch readiness

Reviewed 12 December 2026, India Standard Time. Validate platform and legal
requirements again before release. Approval and live verification are separate
from the synthetic Stage 9 tests.

## Locally verifiable

- [x] Shared database policy for publishing and scheduling, including uncertain outcomes.
- [x] MCP code, PKCE, resource binding, refresh rotation, replay detection, and revocation.
- [x] Subscription simulation, durable webhook inbox, financial review, and production payment gates.
- [x] Authenticated export, explicit account deletion, retention separation, and security limits.
- [x] Landing page, restricted public registration, default no-index, and development-only drafts.
- [x] SQLite and PostgreSQL migrations, operational summaries, and synthetic launch demonstration.

## Requires deployed verification

| Severity | Verification | Release gate |
|---|---|---|
| High | Oracle Mumbai capacity, approved provisioning, TLS certificates, trusted proxy/header behavior, and warmed VM CPU, memory and disk measurements | Private beta |
| Critical / High | Review both native image scans and the [owner decision sheet](DEPLOYMENT_OWNER_DECISIONS.md), close applicable findings or obtain explicit time-limited owner acceptance, and verify clearance for the exact selected image IDs | Production deployment |
| High | Real LinkedIn callback, actual permission grant, API version and quotas; controlled member publishing after authorization | Private beta with LinkedIn |
| High | Live ChatGPT private connection, pinned client identity and callback, refresh timing, revocation, workspace policy, and fallback re-consent | Private beta with ChatGPT |
| High | Restore drill, reviewed backup retention, removal of deleted accounts before enabling traffic from an old restore, monitoring and incident contacts | Private beta |
| High | Independent security verification against the approved deployed environment | Public onboarding |
| High | Razorpay test hosted checkout, renewals, verified webhooks, acknowledgement timing, retries, cancellation, and statement comparison | Commercial payments |

## Requires owner or external approval

| Severity | Decision | Release gate |
|---|---|---|
| High | Owner approval for Oracle provisioning within the ₹0/month budget | Private beta |
| High | Approved privacy notice, terms, acceptable use, support and incident contacts, policy for backup retention, and LinkedIn consent/permission review | Private beta with real member data and public onboarding |
| High | Recovery, verification and outbound email plan. Private beta can use an explicitly authorized human support process after approval | Public onboarding |
| High | Owner approval to open public web access, registration and indexing. Determine jurisdiction, audience/age and accessibility obligations | Public onboarding |
| High | Verify OpenAI directory eligibility for this third-party integration, complete required HTTPS policy/support URLs and publisher/domain verification, obtain review approval | Public ChatGPT distribution |
| Critical | Merchant verification, final pricing, currency, tax registration and invoicing decisions, approval to activate a separately reviewed live payment path | Commercial payments |
| Critical | Refunds, partial refunds, disputes, chargebacks, reversals, settlement controls, accounting reconciliation, and production payment failure alerts | Commercial payments |
| Medium | Confirm trade name and trademark display; verify disclosures and content restrictions with the platform and owner | Public onboarding |

## LinkedIn integration

Social Publisher publishes text to the connected member ID. It requests
`openid profile w_member_social`. New connections omit the email scope and do
not save the provider email. The browser explains when profile data is fetched,
how the credential and approved text are used, and how to disconnect or delete.
OAuth tokens expire independently of MCP. Reconnect through LinkedIn for fresh
consent. There is no LinkedIn automatic refresh, bulk posting, analytics,
organization posting, scraping, or background profile fetching.

The versioned client sends `POST /rest/posts`, `Linkedin-Version: 202610`, and
`X-Restli-Protocol-Version: 2.0.0`. The self-serve share guide describes the
older UGC endpoint, while the Posts API documents the versioned replacement.
October 2026 is within the published minimum support window as of this
review. Verify the actual developer application access and sunset date.
LinkedIn documents daily app and member limits and displays account-specific
limits in its developer portal. Respect HTTP 429 and approval rules. Scheduling
sends only a separately confirmed post at its selected time. Confirm that
this workflow is allowed for the granted product and intended use.
Deletion and disconnect remove live stored credentials, subject to the backup
restore gate. Review consent, storage, branding and reporting duties with the
owner before collecting real member data.

[Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-11) ·
[API versioning](https://learn.microsoft.com/en-us/linkedin/marketing/versioning?view=li-lms-2026-11) ·
[Member publishing](https://learn.microsoft.com/linkedin/consumer/integrations/self-serve/share-on-linkedin) ·
[Rate limits](https://learn.microsoft.com/en-us/linkedin/shared/api-guide/concepts/rate-limits) ·
[LinkedIn API terms](https://developer.linkedin.com/legal)

## ChatGPT distribution

Private custom MCP connections depend on the workspace’s capability and
authorization, plus a working HTTPS callback and approved client registration.
The app supports a pinned ChatGPT Client ID Metadata Document identifier with
an exact configured redirect, or a predefined opaque client for compatible
clients. It does not fetch arbitrary discovery URLs or support dynamic
registration or private-key JWT client assertions.

Public directory guidelines allow signing in to an existing paid account and
using included features. Digital subscription sales and upsells are prohibited
in the plugin. An informational entitlement page may be allowed, but checkout
and pages that initiate an upgrade or purchase are prohibited destinations.
Stage 8’s pricing page can initiate test checkout and is unsuitable as that
destination. `MCP_DIRECTORY_SAFE=true` removes the subscription tool and
pricing links from limit results. Leave the public gate closed. OpenAI also
restricts plugins that primarily act as unofficial third-party connectors.
Request an eligibility assessment before planning a directory submission.

The existing tools declare read-only and write hints. Write tools prepare a
request and require browser confirmation of the exact action before dispatch.
Review descriptions, minimization, confirmation, current branding, privacy,
terms and support URLs, demo access and acceptance cases. A working private
connection and a compatible tool set do not grant directory approval.

[OpenAI authentication](https://developers.openai.com/plugins/build/auth) ·
[Directory guidelines](https://developers.openai.com/plugins/plugin-guidelines) ·
[Submission](https://developers.openai.com/plugins/deploy/submission)

## Release evidence and approvals

| Release | Current status and dependency | Severity | Required approval and evidence |
|---|---|---|---|
| Private beta infrastructure | Waiting for Mumbai capacity and an Always Free estimate | High | Owner approves exact resources after reviewing quota, capacity and the full cost estimate. |
| Private beta deployment | Waiting for an approved VM and deployment secrets | High | Operator verifies public HTTPS, PostgreSQL TLS, worker health, isolation, encrypted restore and actual CPU, memory and disk usage. Owner approves invitations. |
| Private beta LinkedIn | Waiting for an approved developer app and deployed HTTPS | High | Owner approves member tests after checking scopes, quotas, consent and deletion. Record the callback and publishing result. |
| Private beta ChatGPT | Waiting for HTTPS, client registration and workspace authorization | High | Workspace admin approves the connection. Record live authorization, refresh, revocation and re-consent. |
| Private beta support and recovery | Draft policies and local runbooks exist | High | Owner approves privacy, incident and support contacts and deletion procedures. Record an isolated backup and incident drill. |
| Public onboarding | Waiting for private beta, legal review, recovery and email | High | Owner approves registration and support policies. Record independent deployed security verification, verified recovery and abuse response. |
| Public ChatGPT distribution | Waiting for eligibility and platform review | High | Owner authorizes submission. Obtain platform approval and verify listing URLs and directory-safe behavior. |
| Commercial payment sandbox | Waiting for merchant onboarding and approved test ingress | High | Owner approves test use. Record hosted checkout, actual events, replay, acknowledgement timing and reconciliation. |
| Commercial policy | Waiting for pricing, tax, invoicing, refunds, disputes and settlement decisions | Critical | Owner and advisers approve disclosures, invoice treatment and financial procedures. |
| Live payments | Disabled until sandbox, policy and operations are verified | Critical | Owner explicitly approves a separately reviewed live deployment. Record cutover and rollback evidence. |

## Production handoff

1. Recheck Mumbai capacity using the approved monitor or a separate read-only check. Record the shape, OCPUs, memory and availability domain.
2. Verify Always Free eligibility for compute, volumes, backups, networking and traffic. Obtain a complete ₹0/month estimate and explicit approval before creating the VM.
3. Create the approved VM, configure key-based SSH and narrow ingress, and install Docker from the official repository. Confirm the native architecture.
4. Check out the verified Stage 9 commit. Review architecture-specific image results before promoting that build.
5. Configure distinct app, PostgreSQL, TLS and backup credentials through protected input outside Git. Initialize PostgreSQL on its private network, run explicit migrations and apply runtime grants.
6. Configure the approved hostname and Caddy HTTPS. Start web and worker behind the setup CIDR with public features closed. Verify health, TLS, isolation, heartbeat and resource use.
7. Create and restore an encrypted backup in isolation. Apply the recovery controls for deleted accounts, revoked grants, pending approvals and uncertain dispatch before cutover from an old restore.
8. Verify LinkedIn OAuth and obtain approval for a member-publishing test. Configure the pinned private MCP client and verify live refresh and revocation. Keep browser consent access restricted to approved operators and pilot users.
9. Record private-beta evidence. Enable public registration, indexing, distribution or live payments only after their respective approvals.

[Oracle deployment](ORACLE_FREE_DEPLOYMENT.md) · [Production runbook](DEPLOYMENT.md) · [Operations](OPERATIONS.md)
