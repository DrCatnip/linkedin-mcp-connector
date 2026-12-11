# Social Publisher privacy data map

This inventory covers the hosted dashboard, publishing worker, private MCP
server and test payment workflow. Production data resides in PostgreSQL.
SQLite is used for isolated local development.

| Data | Purpose and location | Access, retention and deletion |
|---|---|---|
| Account email, password hash, account creation time, session version | Sign-in and session invalidation in `users` and `account_security` | The app and authorized operators; scrypt hashes are excluded from export. Delete on account closure. Outbound email is disabled. |
| LinkedIn member ID, display name, legacy email and token expiry | Select the posting profile in `linkedin_connections`. New links omit provider email | Scoped to the account; remove connection and credential on disconnect. No background profile polling. |
| LinkedIn OAuth access token | Authenticate authorized posts through the worker or web service | Fernet-encrypted in the database, decrypted for use, never exported. Deletion and disconnect remove the live copy. |
| MCP authorization and access | Hashed code, bearer and refresh identifiers; family, client, issuer, resource, scope and expiry | Authenticated administration and limited operator access. Authorization requests expire after 10 minutes, granted codes after two minutes, and access after up to 30 minutes. Refresh inactivity and absolute limits default to seven and 30 days. Maintenance prunes expired credentials in bounded batches. |
| MCP approvals | User-approved action payload and request deduplication in `mcp_action_approvals` | Browser owner only. Remove actionable payload after consumption, revocation or expiry. Deduplication rows expire after the approval lifetime plus the existing 30-day retention window. |
| Draft text, schedules, publication status and references | Preview, dispatch, cancellation, and support in `linkedin_posts`; usage counters in `publishing_usage` | Tenant-scoped. Plan history limits restrict the interface. Export includes the user’s retained records irrespective of plan. Account deletion removes live history and pending jobs. |
| Subscription plans, payments, and checkout state | Entitlement and financial integrity in billing tables | Web view and export expose the owner's permitted records. Razorpay holds hosted payment information. The app retains provider references, exact amounts, currency, periods and statuses. |
| Webhook receipts, payment inbox and financial notices | Verify capture, retry and reconcile refunds, disputes and exceptions | The inbox stores an allowlisted projection only, then clears it after successful processing. Review rows keep limited references for operator review. Raw webhook bodies, names, card details, secrets and billing addresses are excluded. |
| Detached financial records | Support settlement, chargeback and accounting review after deletion | Retain only payment/subscription references, plan, amount, currency and date. Remove account linkage, identity and content. References are pseudonymous and can still be correlated at the provider. Operator-only. |
| Operational and security records | Monitor errors, authentication attempts, usage and worker health | Structured logs use event types, coarse counts and internal identifiers when needed. Rate buckets store keyed digests and expire at window boundaries. Production default rotates three 10 MB files per service. |
| Database backups and downloaded exports | Recovery and portability | Operator and user respectively. Encrypted backup copies can contain historical personal data and credentials. Users should store exported files privately. |

Stripe is not an integrated processor. LinkedIn receives OAuth traffic and
approved publication text. The configured ChatGPT workspace receives tool
inputs and outputs that are needed for the interaction. Razorpay test checkout
handles financial entry externally. The intended infrastructure is Oracle
Mumbai, pending deployment. Determine contracts, locations, cross-border
safeguards and actual retention for these recipients before processing real
customer data.

Account deletion requires the current password and a confirmation. Resolve
open subscriptions, unresolved checkouts and known pending payment
reconciliation before deletion. Dispatch already authorized may complete on
LinkedIn. Posts on LinkedIn, ChatGPT conversations, provider records and
historical backups require separate handling. A restore runbook must remove
deleted accounts and revoke any restored grants before the service resumes.
An external deletion register with restricted access and approved retention
is a launch requirement. This workspace uses disposable data exclusively.

Post export is paginated at 250 posts with an approximately 8 MiB response
limit. Use `posts_next_cursor` as the next request's `posts_after` value.
Contact the operator for an assisted export if related-record limits apply.

`FINANCIAL_RETENTION_DAYS` sets a review date when financial records are
detached. The development proposal is 2,922 days and is not a statutory
determination. The current command reports past-due records for approved
operator disposal. Operational retention for financial notices and
exceptions, backup retention, and any legal holds require written approval.

[Review-only legal drafts](LEGAL_DRAFTS.md) · [Launch gates](LAUNCH_READINESS.md)
