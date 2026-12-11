# Stage 9 progress

- [x] Verified Stage 8 checkpoint `71f5656dab8cff8fbdd7505fcb6dca9d1a423421`.
- [x] Added MCP refresh rotation, replay revocation, and browser and client revocation.
- [x] Added account security controls, tenant-scoped export, explicit deletion, and separated payment retention.
- [x] Added a durable test webhook inbox, read-only reconciliation, and operational reporting.
- [x] Added production feature gates, landing and onboarding pages, privacy data inventory, and review-only legal drafts.
- [x] Reviewed current LinkedIn, OpenAI, Razorpay, OAuth, and Indian government guidance.
- [x] Passed 140 SQLite and 14 PostgreSQL tests with zero failures, errors, or skips.
- [x] Verified PostgreSQL runtime grants and encrypted restoration of billing, retention, refresh, and ownership records in disposable databases.
- [x] Checked 63 Python files, dependencies, Compose, Caddy, shell scripts, Git whitespace, and sensitive paths.
- [x] Measured 20 synthetic webhook acknowledgements over eight local clients. Maximum observed response was 0.263 seconds with zero provider lookups during ingress.
- [x] Obtained approval for the Stage 9 Git checkpoint and CI validation.
- [x] Audited account deletion races, refresh rollback, webhook lease exhaustion, export size limits, and directory-safe surfaces.
- [x] Repeated the 20-request webhook test at concurrency eight. Local minimum 2.8 ms, median 3.6 ms, maximum 172.0 ms, zero failures, and zero provider lookups.
- [x] Revalidated the staged snapshot with 143 SQLite and 16 PostgreSQL tests, no failures, errors or skips.
- [x] Corrected the native closed-LinkedIn probe. Both native smoke and image audit steps executed successfully on that fix.
- [x] Reviewed inherited image advisories and added targeted Bookworm updates for the application image.
- [ ] Review remaining image findings and the exact deployment digests before VM cutover.
- [ ] Verify external integrations and obtain the approvals in the launch checklist.

## Safe local demonstration

```powershell
.\.venv\Scripts\python.exe -B verify_tests.py --demo-launch
```

The isolated demo registers a synthetic user, assigns Free, simulates LinkedIn
connection, authorizes MCP, expires an access token, refreshes it, and rejects
a replay. The user reconnects, previews and approves a mock publication,
receives a verified synthetic upgrade, views billing, exports data, and
deletes the account. The demo checks revoked access, the removed pending job,
the retained payment, and the operator health report. It uses an Alembic
temporary database and synthetic provider fixtures.

[Launch checklist](LAUNCH_READINESS.md) · [Operations](OPERATIONS.md) ·
[Security](SECURITY.md) · [Privacy data map](PRIVACY_DATA_MAP.md) ·
[Review-only legal drafts](LEGAL_DRAFTS.md)

## Working tree

The implementation and final audit add 15 files and modify 32 relative to
Stage 8 checkpoint `71f5656dab8cff8fbdd7505fcb6dca9d1a423421`.

| Status | Files |
|---|---|
| New documentation | `LAUNCH_READINESS.md`, `LEGAL_DRAFTS.md`, `OPERATIONS.md`, `PRIVACY_DATA_MAP.md`, `SECURITY.md`, `STAGE9_PROGRESS.md` |
| New modules, revisions and tests | `launch_web.py`, `operator_tools.py`, `payment_inbox.py`, `security_controls.py`, `stage9_schema.py`, `migrations/versions/0007_launch_security.py`, `postgres_migrations/versions/0004_pg_launch_security.py`, `test_launch_security.py` |
| Modified documentation | `BILLING.md`, `DEPLOYMENT.md`, `MIGRATIONS.md`, `ORACLE_FREE_DEPLOYMENT.md`, `REMOTE_MCP.md` |
| Modified runtime | `billing.py`, `billing_admin.py`, `billing_dashboard.py`, `config.py`, `database.py`, `db_models.py`, `mcp_store.py`, `publish_worker.py`, `remote_dashboard.py`, `remote_mcp.py`, `remote_oauth.py`, `saas_db.py`, `web_app.py`, `wsgi.py` |
| Deployment and CI | `.github/workflows/ci.yml`, `Dockerfile`, `compose.production.yaml`, `deploy/Caddyfile`, `deploy/audit-production-images.sh` (new), `deploy/postgres/grant-runtime.sql`, `deploy/postgres/restore-disposable.sh`, `deploy/production.env.example`, `deploy/smoke-production.sh` |
| Modified validation | `postgres_integration.py`, `test_billing.py`, `test_migrations.py`, `test_remote_mcp.py`, `verify_tests.py` |
