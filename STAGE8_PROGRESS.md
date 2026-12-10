# Stage 8 progress

- [x] Verified the Stage 7 checkpoint and reviewed payment provider documentation.
- [x] Added configurable plan limits and durable usage accounting.
- [x] Added billing migrations, pricing, dashboard, and test-only Razorpay integration.
- [x] Added MCP usage reporting and shared entitlement enforcement.
- [x] Added a read-only operator billing summary.
- [x] Exercised the synthetic commercial workflow.
- [x] Completed the initial Stage 8 validation with 119 SQLite and 12 PostgreSQL tests.
- [x] Verified an encrypted PostgreSQL backup and disposable restore of billing data, usage, and ownership constraints.
- [x] Checked Python syntax, dependencies, Compose and Caddy configuration, deployment shell syntax, Git whitespace, and sensitive paths.
- [x] Obtained approval for the final checkpoint and CI validation.

## Launch readiness

### Before public onboarding

- [ ] Confirm Oracle Mumbai capacity, then obtain provisioning approval for the Always Free deployment.
- [ ] Verify public HTTPS, PostgreSQL TLS, worker health, backup recovery, and operational and security alerts.
- [ ] Publish a privacy policy and terms of service. Verify data deletion and LinkedIn platform compliance.
- [ ] Verify live ChatGPT integration and reconnect behavior. Design secure refresh rotation before unattended use.
- [ ] Review ChatGPT public distribution requirements before requesting any public submission approval.

### Before accepting payments

- [ ] Complete the public onboarding prerequisites and Razorpay merchant eligibility review.
- [ ] Verify real sandbox checkout, renewals, cancellation, and webhook delivery on approved HTTPS. Measure webhook acknowledgement against Razorpay’s delivery window and verify safe replay after delays or downtime.
- [ ] Approve final pricing, taxes, invoicing, and customer disclosures.
- [ ] Establish refund, partial refund, chargeback, dispute, reversal, and settlement reconciliation policies and operational handling.
- [ ] Verify billing alerts, secret rotation, and a separately approved live-only activation path.

See [Billing and entitlements](BILLING.md) for the demonstration. The Stage 6B
capacity monitor and deployment tracker remain separate.
