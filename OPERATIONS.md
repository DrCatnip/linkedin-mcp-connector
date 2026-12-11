# Social Publisher operations

Use the approved database, host access, and restricted operator role for
production diagnostics. Keep database URLs and secrets outside the checkout.
Run exercises with disposable databases and synthetic data before deployment.

## Local diagnostic commands

```powershell
.\.venv\Scripts\python.exe -B verify_tests.py --demo-launch
.\.venv\Scripts\python.exe -B billing_admin.py --sqlite C:\path\to\disposable.sqlite3
.\.venv\Scripts\python.exe -B billing_admin.py --sqlite C:\path\to\disposable.sqlite3 --review
```

For the approved PostgreSQL deployment, supply the explicitly configured
database URL privately and use `billing_admin.py --postgres`. Both variants
read only. `--review` adds limited provider references and the sanitized queue
status. Use `--statement` with a complete, approved captured-payment CSV for
the same merchant and product. Keep only `payment_id,amount_minor,currency`
columns. It reports missing and mismatched references without making any
financial changes. Compare payment and refund records with the provider dashboard
using the provider reference, state, amount, currency and settlement batch.
Keep the reconciliation report in the approved private financial system.
Never send raw payment payloads or credentials through support channels.

The production container includes `operator_tools.py status`. It reports
database readiness, scheduled failures, uncertain outcomes, the local worker
heartbeat, aggregate payment states, disk capacity and optional encrypted
archive age and byte size. Use `--backup` only with an explicit archive path
accessible from the command’s container or host. Run the heartbeat command
in the worker container because the heartbeat is local. Inspect VM memory,
CPU and PIDs with `docker stats --no-stream` or host equivalents. There is no
paid monitoring service. Configure alerts and test thresholds on the
approved host.

Use `operator_tools.py invite` only for an authorized private beta account.
It requires explicit input and masked password entry from a terminal.
There are no default administrator credentials. The intended user should
set their own password after first sign-in. Do not use this command as an
unauthenticated account recovery mechanism. There is no password reset,
identity verification workflow, or outbound provider configuration yet.

## Incidents and recovery

| Signal | Response |
|---|---|
| `/health/live`, `/health/ready`, or `/health/mcp` fails | Check app/DB service state, TLS, schema head, role grants and MCP configuration. An unconfigured MCP endpoint reports disabled. |
| Worker heartbeat stale or scheduled failures rise | Check local heartbeat, logs, DB access and provider availability. Check the user’s authorization and limits before further dispatch. |
| Publishing outcome uncertain | Verify on LinkedIn before proposing a fresh submission. Workers leave interrupted dispatches uncertain and retain the allowance. |
| Auth failures or limit alarms | Check the coarse area, volume and proxy trust. Do not log or collect credentials to diagnose. Revoke affected sessions or MCP families through approved channels. |
| Webhook storage error | Keep billing disabled in production. In test, confirm durable database access and that Razorpay can retry. See the payment inbox for reconciliation after acceptance. |
| Financial review backlog | Compare provider references and statuses against the operator’s records. Review ambiguous renewals, reversals and settlement discrepancies under approved policy. The application does not submit refunds, dispute actions or entitlement reversals. |
| Backup missing, expired or restore fails | Follow the existing backup instructions, restore to a disposable isolated target, verify both ownership and saved security/billing data, then follow the approved cutover procedure. |

Review `PUBLISHER_LOG_MAX_SIZE` and `PUBLISHER_LOG_MAX_FILES`. Standard logs
exclude token and approval URLs and payment bodies. Reports avoid raw personal
data. Approve an incident playbook for affected-user notices and provider
reporting before beta. Review [LinkedIn incident terms](https://developer.linkedin.com/legal)
and [Razorpay webhook delivery guidance](https://razorpay.com/docs/webhooks/best-practices).

For emergency shutdown, close the relevant gate in the approved environment
and redeploy that configuration. Stop the worker if publishing must cease.
For suspected compromise, revoke affected authorizations and sessions, then
review pending and in-flight work. For disk pressure, stop new writes before
the disk fills and verify a current encrypted backup before cleanup.

The retention interface reports detached financial rows, including records
past the configured review date. The application retains them until authorized
operator disposal under accounting rules and legal holds. Rotate encrypted
backups according to approved retention. A restored pre-deletion snapshot
could resurrect a credential; keep it isolated while applying deletion and
revocation instructions and verifying access. Use [deployment](DEPLOYMENT.md)
and the [launch gates](LAUNCH_READINESS.md) for approval and cutover.
