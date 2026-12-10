# Billing and entitlements

Stage 8 has a local Razorpay test integration. Production payment routes are
disabled. The app keeps the existing dashboard, database, and worker.

## Plans

These are development defaults. Final prices, taxes, renewal terms, and limits
need approval before launch. `BILLING_PLANS_JSON` overrides the defaults by plan
key. Prices are integer minor units and the currency is a three-letter code.

| Plan | Monthly INR | LinkedIn accounts | Posts per usage period | Pending schedules | History | ChatGPT MCP |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Free | ₹0 | 1 | 5 | 3 | 7 days | Included |
| Pro | ₹299 | 1 | 100 | 50 | All | Included |
| Business | ₹799 | 1 | 500 | 200 | All | Included |

Example for a disposable development shell:

```powershell
$env:BILLING_PLANS_JSON = '{"free":{"posts":2},"pro":{"price_minor":29900,"currency":"INR"}}'
```

Free is the implicit entitlement for a new or pre-existing account with no
verified paid period. No trial, automatic conversion, payment method, or
subscription row is required for Free. The schema preserves existing accounts,
schedules, history and MCP authorizations. Pre-migration posts are not charged
retroactively. Extra legacy connections are retained. Only the oldest connected
accounts within the current limit can dispatch. Disconnect an older connection
to make a later one eligible. History visibility does not delete stored posts.
The existing lists still bound their result sizes.
Each test checkout stores its exact price and entitlement terms. Plan configuration
changes affect new checkout agreements and the Free plan. Existing paid agreements
keep their saved limits, features, price, and currency until they end.

## Usage policy

The usage month starts on the first day of each UTC calendar month, separately
from Razorpay's subscription renewal date. Upgrades and downgrades change the
ceiling in the existing usage month. They do not reset the count.

- Scheduling reserves a pending slot. Cancellation releases that slot and
  consumes no publishing allowance. Edits keep the same slot.
- Immediate and scheduled publishing reserve one allowance per post in the
  same database transaction as dispatch authorization. SQLite serializes
  writers and PostgreSQL serializes entitlement changes per user. Network
  requests run after the transaction commits.
- Confirmed delivery and uncertain delivery retain the allowance. Known
  rejection, a pre-send failure, and a retryable HTTP 429 release it when the
  outcome is durably recorded. Unresolved attempts retain it conservatively.
  A retry after a known 429 rechecks the current month and plan.
- A schedule that crosses months uses the dispatch month's allowance. The
  worker checks paid access, account and pending-slot eligibility at dispatch.
  If a downgrade leaves excess pending jobs, the oldest pending schedules
  have priority. An ineligible due job remains in history as failed with
  actionable guidance. No schedule is silently removed or silently retried.
- MCP proposals report structured limits and an application-hosted pricing
  link. A browser approval still checks the current policy before dispatch.
  The read-only subscription tool exposes plan, limits, usage, and reset date
  without returning billing records or credentials.

## Provider and local demonstration

Razorpay's India subscriptions support hosted checkout and recurring methods
including UPI AutoPay, e-mandate and eligible cards. Razorpay lists a standard
domestic gateway rate of 2% plus GST and advertises a time-limited subscription
add-on of 0.5%, with 0.9% shown as its usual add-on. Confirm the merchant's actual
fees and supported methods, currency, settlement, and international eligibility
during onboarding. Stripe Billing also supports relevant mandate flows and
lists 0.7% of Billing volume on its India pricing page. New India Stripe
accounts are invite-only. Neither provider guarantees merchant approval.
[Subscriptions](https://razorpay.com/subscriptions/) · [Gateway pricing](https://razorpay.com/pricing/) ·
[Merchant activation](https://razorpay.com/blog/razorpay-merchant-activation-checklist/) ·
[Stripe India onboarding](https://support.stripe.com/questions/stripe-accounts-are-invite-only-in-india?locale=en-GB) ·
[Stripe Billing pricing](https://stripe.com/in/billing/subscriptions/pricing) ·
[India recurring payment requirements](https://docs.stripe.com/india-recurring-payments)

Run the complete synthetic commercial workflow from the repository:

```powershell
.\.venv\Scripts\python.exe -B verify_tests.py --demo-billing
```

It uses a disposable migrated SQLite database, synthetic logins and payment
fixtures, and mocked LinkedIn and Razorpay calls. It covers the Free plan,
dashboard and MCP racing for one allowance, a hosted checkout response,
verified payment, duplicate webhooks, and cancellation/expiry. It needs no
Razorpay account or credentials.

For a real sandbox run, use an isolated development deployment with an empty
or synthetic migrated database. Set the values from `deploy/billing.env.example`
privately outside Git. Configure Razorpay Test mode with monthly Pro and
Business plan IDs at the exact app amount and currency and a separate webhook
signing secret. Configure a dedicated test endpoint for
`POST /billing/webhooks/razorpay` only after arranging approved HTTPS ingress.
Do not point Razorpay at the production dashboard. Run the synthetic example
until the test merchant and endpoint are available.
[Test subscriptions](https://razorpay.com/docs/payments/subscriptions/test/) ·
[Create subscription](https://razorpay.com/docs/api/payments/subscriptions/create-subscription/)

## Webhook and lifecycle policy

The route verifies the raw-body HMAC and checks the merchant before trusting
provider data. It reconciles subscription and customer references through
the authenticated test API. A captured charge must match the saved plan,
amount, currency, and billing window. The event receipt, payment record,
and entitlement update commit together. Event ID, payment ID, and
subscription-period constraints prevent duplicate activation even if the
delivery ID is changed. Browser redirects and mandate authorization alone
do not grant premium access. Stale failures do not roll back a later charge.
Late notices for periods that have already ended are recorded without extending
access. Overlapping charges and charges dated at or after cancellation are recorded
for manual review. A legitimate final charge that predates terminal status can
still be verified if its paid period is current and the subscription slot remains open.

The checkout reserves one open subscription per user and verifies the
configured provider plan price before creation. A pending checkout can be
reopened without issuing a second create request. Test checkout uses up to
12 monthly cycles. If provider creation or
cancellation is ambiguous, reconcile in the test merchant dashboard before
any manual retry. Paying users request cancellation at the end of the paid
period. After expiry they return to Free. An upgrade from an existing paid
plan requires ending that subscription and selecting the next plan. This
stage has no proration or free trial conversion. Verified refund and dispute
notices are deduplicated and counted as `manual_review`. The recorder does not
alter paid access, issue refunds, or settle disputes. Reversals, partial refunds,
chargebacks, and settlement discrepancies require provider-dashboard reconciliation.
[Webhook security](https://razorpay.com/docs/webhooks/validate-test/) ·
[Subscription events](https://razorpay.com/docs/payments/subscriptions/subscribe-to-webhooks/) ·
[Cancellation API](https://razorpay.com/docs/api/payments/subscriptions/cancel-subscription/) ·
[Refunds API](https://razorpay.com/docs/api/refunds/)

## Administration and rollout

There is no web administrator or default admin credential. A machine
operator can run read-only aggregate reconciliation:

```powershell
.\.venv\Scripts\python.exe -B billing_admin.py --sqlite C:\path\to\disposable.sqlite3
```

For PostgreSQL use `--postgres` with an explicitly exported authorized
`DATABASE_URL`. The CLI displays aggregate plan, payment and webhook results.
It cannot grant or revoke access or modify payment records.

SQLite head is `0006_billing`. PostgreSQL head is `0003_pg_billing`. Apply
the normal explicit migration and runtime-grant steps during an approved
deployment. A downgrade in production or of populated tables requires `-x confirm_billing_data_loss=yes`
before the `downgrade` subcommand. Stop writers and verify an encrypted backup first. Keep the
database backup encrypted. Treat sandbox billing data as synthetic and do
not promote it into production. Production Compose forces billing disabled,
and the adapter refuses test activation outside development.

Before commercial launch, approve final pricing, currency, tax and invoice
treatment, cancellation/refund and dispute policy, merchant eligibility,
payment routing, customer disclosures, and reconciliation procedures. Test
actual sandbox payloads and hosted checkout on approved infrastructure before
adding a live-only activation path. The MCP token still expires after 30
minutes and requires renewed consent. Verify the reconnect workflow and
design secure refresh rotation before relying on unattended paying-user use.
