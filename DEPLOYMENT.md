# Stage 6A deployment guide

## Architecture

Run Gunicorn and the publishing worker as separate processes from the same image.

For Stage 7, [Remote MCP](REMOTE_MCP.md) documents the optional Uvicorn
entry point, OAuth configuration, rollout, and required database migration.

Stage 8 applies local plan limits in production but keeps payment processing
disabled. Follow [Billing](BILLING.md) for migrations and test-mode setup and the
[Stage 8 launch checklist](STAGE8_PROGRESS.md#launch-readiness) before public onboarding.
Stage 9 adds browser and MCP security controls, webhook reconciliation, and
operator diagnostics. Before opening any gates, follow
[Stage 9 launch readiness](LAUNCH_READINESS.md) and [operations](OPERATIONS.md).
Production registration, indexing, LinkedIn OAuth initiation, unrestricted web
access, outbound email and payments default to closed or disabled. Public MCP
network exposure requires the existing explicit edge gate.
Indexing requires explicit approval for both public web access and indexing.
Review the architecture-specific image audit before promoting a build.
Both use PostgreSQL and the same token-encryption key. The web service also needs
the Flask session secret and LinkedIn OAuth client configuration. A TLS reverse
proxy serves public HTTPS and forwards requests to Gunicorn on a private network.
Both processes use short database transactions. A worker releases its database
transaction before making a LinkedIn request.

Windows development can continue using the Flask development entry point and
SQLite. PostgreSQL requires version 15 or newer. Scheduling does not require
Redis or another queue service.

For the single-VM production Compose stack with Caddy and a zero-cost
infrastructure target, use the [Oracle Always Free runbook](ORACLE_FREE_DEPLOYMENT.md).

## Local SQLite on Windows

Use a disposable database when trying migrations for the first time.

```powershell
$publisherDemo = Join-Path ([System.IO.Path]::GetTempPath()) ("linkedin-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $publisherDemo | Out-Null
$env:DATABASE_PATH = Join-Path $publisherDemo "publisher.sqlite3"
$env:MIGRATION_DATABASE_PATH = $env:DATABASE_PATH
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -B verify_tests.py
```

To start the development dashboard, provide the development settings described
in `.env.example` and run `.\.venv\Scripts\python.exe web_app.py`. Run
`.\.venv\Scripts\python.exe publish_worker.py` in a second shell with the same
database path and token key. A connected account and due schedule will cause a
real publish when the worker runs. For a demonstration with mocked publishing,
use the test command above or `python -B -m unittest test_scheduling.DashboardSchedulingTests`.
See [SQLite migration and scheduling instructions](MIGRATIONS.md).

## PostgreSQL and explicit migration

Provision a dedicated PostgreSQL database with an empty `public` schema. Use
separate migration and application roles. The migration role needs permission to
create objects in that schema. After migration, grant the application role
`CONNECT`, `USAGE` on the schema, read/write access to the three application
tables, `USAGE` on their identity sequences, and read-only access to
`alembic_version`. With a dedicated database, grant the corresponding default
privileges to future objects as needed. Keep schema ownership and DDL privileges
with the migration role.

Supply `MIGRATION_DATABASE_URL` to the migration process and `DATABASE_URL`
to the web service and worker. Both accept libpq-style
`postgresql://user:password@host/database?sslmode=verify-full`, with URL-encoded
credentials. Use `sslrootcert=system` when the server CA is in the system trust
store, or specify a mounted CA file with `sslrootcert=/path/to/ca.pem`.
The database adapter defaults to certificate and hostname verification.

```sh
alembic -n postgresql upgrade head
alembic -n postgresql current
```

The separate PostgreSQL Alembic chain starts at `0001_pg_stage6`. It creates the
equivalent application schema directly because the historical SQLite revisions
contain SQLite statements and triggers. The composite foreign key checks both
the account and owner. PostgreSQL detaches only the account column when a
connection is deleted. The post and its owner remain in history. Database
initialization refuses a non-empty unversioned schema. Applications check the
schema before accepting traffic or starting the worker and never run migrations.
The unchanged SQLite chain stays under the default Alembic configuration,
including its backup and baseline-stamping safeguards.

## Docker Compose simulation

Use Docker Compose with a disposable configuration file outside the image.
The following are placeholder values. Choose synthetic values for smoke tests.

```dotenv
POSTGRES_DB=publisher_local
POSTGRES_USER=publisher_local
POSTGRES_PASSWORD=replace-with-a-local-password
DATABASE_URL=postgresql://publisher_local:replace-with-a-local-password@db/publisher_local?sslmode=disable
FLASK_SECRET_KEY=replace-with-a-distinct-random-session-secret
TOKEN_ENCRYPTION_KEY=replace-with-a-generated-fernet-key
LINKEDIN_CLIENT_ID=synthetic-development-id
LINKEDIN_CLIENT_SECRET=synthetic-development-secret
LINKEDIN_REDIRECT_URI=https://publisher.example.test/redirect
```

Compose enables the explicit local PostgreSQL TLS exception on its internal
network. The host publishes the web port to loopback and leaves the database port
private. The database volume survives service stops. The worker and web
containers run as the same non-root user and share the application image.

```sh
docker compose --env-file .env.production.local config --quiet
docker compose --env-file .env.production.local build
docker compose --env-file .env.production.local up -d db
docker compose --env-file .env.production.local run --rm migrate
docker compose --env-file .env.production.local up -d web worker
docker compose --env-file .env.production.local ps
docker compose --env-file .env.production.local exec worker python publish_worker.py --healthcheck
```

An internal HTTP health request works immediately after migration. For an
authenticated browser simulation, put an HTTPS reverse proxy in front of the
web service, route the callback hostname to it, and set
`WEB_TRUSTED_PROXIES` to the exact proxy source address as seen by Gunicorn.
On a bridged container network this can differ from the host's loopback address.
Synthetic LinkedIn client values are sufficient for health checks and cannot
complete OAuth. The mock-based test runner does not require a LinkedIn account.

## Service configuration and health

Use environment injection from the deployment platform or a secret manager.
Production entry points use the process environment. Serve only through a proxy
that removes incoming forwarding headers and sets a single trusted
`X-Forwarded-Proto: https` value. Restrict Gunicorn's port to that proxy and
private health probes. The OAuth callback must be the real HTTPS
`/redirect` URL registered with LinkedIn. Its hostname is also the trusted
Flask host. Session cookies use Secure, HttpOnly and SameSite=Lax.

| Setting | Purpose |
| --- | --- |
| `APP_ENV` | Set to `production` for the Gunicorn entry point and production worker. |
| `DATABASE_URL`, `MIGRATION_DATABASE_URL` | Shared database target and separate migration connection. Use verified TLS outside the disposable simulation. |
| `DATABASE_PATH`, `MIGRATION_DATABASE_PATH` | SQLite application and explicit migration paths for local development. |
| `LOCAL_PRODUCTION_SIMULATION` | Set to `1` only for disposable local PostgreSQL on loopback or the Compose `db` service. Omit it for deployment. |
| `FLASK_SECRET_KEY`, `TOKEN_ENCRYPTION_KEY` | Distinct secrets. Keep the Fernet key available to both services and securely backed up. |
| `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_REDIRECT_URI` | Web-only OAuth configuration. |
| `WEB_HOST`, `WEB_PORT`, `WEB_WORKERS` | Gunicorn listen address and process count. Defaults are `127.0.0.1`, `8000`, and `2`. |
| `WEB_TRUSTED_PROXIES` | Comma-separated exact IPv4 or IPv6 addresses. The default trusts no forwarded HTTPS headers. |
| `WEB_TIMEOUT_SECONDS`, `WEB_GRACEFUL_SECONDS` | Default 60 seconds each. Give the supervisor longer to terminate the service. |
| `SESSION_LIFETIME_HOURS` | Permanent session lifetime, default 12 hours. |
| `PUBLISH_WORKER_POLL_SECONDS` | Idle polling interval, default 5 seconds. |
| `WORKER_HEARTBEAT_PATH`, `WORKER_HEARTBEAT_MAX_AGE_SECONDS` | Private local file per worker and maximum heartbeat age, default 420 seconds. The directory must be writable. |
| `LOG_LEVEL` | `INFO`, `WARNING`, or `ERROR`. Defaults to `INFO`. |

```sh
gunicorn -c gunicorn.conf.py 'wsgi:create_app()'
python publish_worker.py
python publish_worker.py --once
python publish_worker.py --healthcheck
```

Use either continuous polling or one-shot worker execution. A persistent worker
writes an atomic heartbeat after a successful loop iteration, even when nothing
is due. Its health check exits nonzero when the heartbeat is missing or stale.
Give each replica a separate local heartbeat file and let the supervisor restart
failed or unhealthy processes. A normal shutdown stops claiming jobs after the
current iteration. Lack of a recorded result after dispatch authorization makes
the attempt uncertain. Only explicit HTTP 429 rejections qualify for bounded
automatic retry. Check the LinkedIn account manually before resubmitting an
uncertain attempt.

- `GET /health/live` reports whether the web process answers.
- `GET /health/ready` returns 200 only when the database is reachable and the
  expected schema is present. It returns a generic 503 otherwise.
- `python health_probe.py` checks readiness inside the web container with the
  configured host header.

Keep health routes internal where practical. Collect structured web and worker
events, including database outages, stale heartbeats, uncertain outcomes, and
history-write failures. Gunicorn access logs omit the request path and query,
including OAuth callback parameters. Configure the reverse proxy to omit
callback query strings and sensitive headers too. Monitor queue delay and
connection usage. Each web worker has a bounded database pool, so size the
database connection limit for all replicas and processes.

## Backups, restoration, and future data transfer

Take encrypted backups of PostgreSQL using managed backups or `pg_dump -Fc`.
Test recovery with `pg_restore --exit-on-error` into a newly provisioned database
before changing any application target. Keep the matching Fernet key in protected
secret storage separate from the dump. Verify schema revision, ownership,
history, and queue state before routing traffic. Keep workers stopped when
restoring a backup. Manually reconcile any post that might have been dispatched
since the backup or was in progress at backup time before restarting publishing.

The PostgreSQL baseline has no destructive downgrade. Plan a forward repair or
restore into a new database and switch back to the matching application version.
For a future SQLite-to-PostgreSQL transfer, quiesce the web and worker, back up
SQLite, and build a fresh migrated PostgreSQL target. In a separately reviewed
transfer, load users, connections and posts in dependency order, preserving
primary keys, encrypted tokens, deduplication keys and UTC timestamps. Advance
identity sequences beyond imported IDs, verify row counts and ownership, and
reconcile unresolved publishing attempts before enabling workers. No automated
transfer is included in this stage.

## Production images and promotion

The [Stage 9.5 tracker](STAGE9_5_PROGRESS.md) records the supported AMD64
and ARM64 upstream image index digests. CI builds the application from
hash-pinned Linux wheels, builds Caddy with targeted Alpine updates, and
builds PostgreSQL 17 with targeted Debian security updates. The worker and
migrate services use the application image. Restore uses the same local
PostgreSQL image as the production database.

For security updates, resolve official replacement digests for both
architectures, update the affected pins, rebuild using new release tags
and repeat the isolated native smoke tests and scans. If a pinned Debian
or Alpine package leaves the signed mirror, update and verify the pin
before rebuilding. Keep copies of the reviewed image artifacts and image
IDs for rollback, then use those image IDs in the deployment approval. A
rebuild may require new approval. Use the [production image clearance](SECURITY.md#production-image-clearance)
check before promoting a release.

For rollback, stop the proxy and runtime services and return to the
previous reviewed checkout and exact cleared images, with a database
schema compatible with that release. Retain an encrypted pre-update
backup and rehearse restores into an isolated database. If database
formats or schemas are incompatible, keep traffic stopped and use an
approved forward fix or recovery into a separate database.

## CI and deployment handoff

The workflow runs the full SQLite suite, a separate PostgreSQL integration suite
against a disposable PostgreSQL service, syntax and dependency checks, and a
container smoke job. The smoke job builds the image, initializes and explicitly
migrates a separate empty PostgreSQL database, and starts Gunicorn and the worker
on an internal network with no external route. It checks liveness, readiness,
worker heartbeat, trusted and untrusted forwarding, and graceful shutdown.
The workflow does not publish an image or deploy services. Run the PostgreSQL
suite locally with `python -B verify_tests.py --postgres` only when
`STAGE6_TEST_POSTGRES_URL` points to a dedicated loopback test server with the
`stage6_test` database and `stage6_ci` role. That role creates new disposable
databases for each test.

Before opening the service to customers, provision TLS and a managed database,
run the migration with the deployment role, confirm the provider-specific proxy
and health routing, test backup restoration, and complete an approved OAuth
smoke test. Put login and signup rate limits at the edge before public exposure.
The worker does not automatically refresh LinkedIn access tokens.

## Frontend packaging

Build the repository Dockerfile with the repository root as context. The pinned multi-architecture Node builder installs the frontend lock with lifecycle scripts disabled and builds /build/static/ui. The Python runtime receives templates and compiled assets, including the font and icon notices. Its entry point, worker and database roles are unchanged. The local Python-only workflow requires npm ci and build from frontend before launch.

No additional Caddy path is public. The existing protected web route also handles /static/ui. The native smoke script checks CSS and JS through Caddy. Rebuild, audit, and clear the exact image IDs on both architectures before deployment. Historical decisions do not cover this image. No CI run, release or provisioning is implied.

For rollback select the complete prior application revision bf1f8dae97817e3474d3eb52db1270013df2816e in a separate checkout or use a previously approved immutable image through the existing release process. Keep the database and gates unchanged. Do not mix a shell and assets from different releases. There is no frontend schema migration.
