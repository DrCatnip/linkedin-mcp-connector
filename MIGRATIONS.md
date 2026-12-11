# Database migrations

The application continues to use SQLite and its existing `DATABASE_PATH`
setting. Alembic is an explicit developer command; importing or starting
`web_app.py` does not run migrations. Starting `web_app.py` directly checks
the application database in read-only mode before starting Flask. Use the
explicit workflows below to prepare a fresh or existing database first.

Every Alembic command requires `MIGRATION_DATABASE_PATH` to be set explicitly
to a SQLite file path. Alembic does not use the application's `DATABASE_PATH`,
load `.env`, or fall back to the application's default database. Set an
absolute path to avoid ambiguity.

The production PostgreSQL migration chain uses an explicit
`MIGRATION_DATABASE_URL` and the `alembic -n postgresql` command.
See [PostgreSQL initialization and deployment](DEPLOYMENT.md).

Current heads are `0007_launch_security` on SQLite and
`0004_pg_launch_security` on PostgreSQL. Stage 9 adds refresh token families,
hashed refresh tokens, token-family linkage, browser session state, rate
counters, a minimized webhook inbox, detached financial retention and
operator review records. Stage 9 downgrade refuses populated security or
retention tables. Stop writers and use forward repair or restore a verified
backup. Existing MCP access tokens keep their original expiry and require
renewed consent before the first refresh token can be issued.

Stage 8 introduced `0006_billing` on SQLite and `0003_pg_billing` on
PostgreSQL for checkout, payment, webhook receipt and publishing
usage tables while preserving the existing app and MCP records. The Stage 8
downgrades remove billing and usage state. Production downgrades and downgrades of populated tables require the explicit
Alembic flag `-x confirm_billing_data_loss=yes` before `downgrade`. Stop writers
and verify an encrypted backup before using it. See [Billing](BILLING.md).

Stage 7 added remote MCP OAuth codes, hashed bearer tokens, and browser
approval records in `0005_remote_mcp` and `0002_pg_remote_mcp`. These revisions preserve account
ownership and post records. Downgrading the Stage 7 revisions drops MCP
authorization and approval state. See [Remote MCP](REMOTE_MCP.md) for
configuration and recovery after restoring a backup.

Install the pinned dependencies before using Alembic:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Read-only schema verification

Set the migration target and run the verifier before selecting a workflow:

```powershell
$env:MIGRATION_DATABASE_PATH = "C:\path\to\database.sqlite3"
.\.venv\Scripts\python.exe verify_migration_schema.py
```

The verifier opens an existing file in SQLite read-only mode and does not stamp,
upgrade, create a missing database, or read application records. It reports one
of these states:

- `EMPTY`: no tables exist. This is suitable for a new baseline upgrade.
- `UNVERSIONED_MATCH`: the existing schema matches the baseline but has not
  been stamped. Stop the application, create and verify a backup, then stamp.
- `UNVERSIONED_MISMATCH`: the unversioned schema differs from the baseline.
  Do not stamp or upgrade it.
- `VERSIONED_MATCH` or `VERSIONED_MISMATCH` means a revision is recorded in
  Alembic's version table and the schema was compared with current application
  metadata. An older revision can report a mismatch before upgrade.
  Use `alembic current` to inspect it and run
  `alembic check` only for a versioned database when checking for pending
  schema operations. An empty version table is treated as unversioned.

Schema matching proves only that table metadata matches. It cannot prove that a
backup contains complete or current data.

## New empty database

Choose a new or empty SQLite path and set it explicitly:

```powershell
$env:MIGRATION_DATABASE_PATH = "C:\path\to\new-empty.sqlite3"
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Alembic rejects an existing non-empty unversioned database before creating or
modifying migration tables. A matching existing schema must be explicitly
stamped first; a mismatching schema must be investigated.
Set the application's `DATABASE_PATH` to the migrated file before starting
Flask.

## Existing unversioned database: verify, back up, and stamp

Stop the Flask application and any other process that can write to the
database. Set the exact existing database path, then run the read-only verifier.
Proceed only if it reports `UNVERSIONED_MATCH`:

```powershell
$env:MIGRATION_DATABASE_PATH = "C:\path\to\existing.sqlite3"
.\.venv\Scripts\python.exe verify_migration_schema.py
```

Create a separate, consistent SQLite backup using SQLite's online backup API:

```powershell
$env:BASELINE_STAMP_BACKUP = "$($env:MIGRATION_DATABASE_PATH).pre-alembic.bak"
.\.venv\Scripts\python.exe -c 'import os, sqlite3; source = sqlite3.connect(os.environ["MIGRATION_DATABASE_PATH"]); backup = sqlite3.connect(os.environ["BASELINE_STAMP_BACKUP"]); source.backup(backup); backup.close(); source.close()'
```

The stamp command independently requires the separate backup file, matching
live and backup schemas, and explicit confirmation:

```powershell
$env:CONFIRM_BASELINE_STAMP = "YES_STAMP_VERIFIED_BASELINE"
.\.venv\Scripts\python.exe -m alembic stamp 0001_baseline
Remove-Item Env:BASELINE_STAMP_BACKUP
Remove-Item Env:CONFIRM_BASELINE_STAMP
```

After a successful stamp, run `alembic upgrade head` against the same
explicit migration target. For a database already at `0002_connection_ownership`,
stop the application, back up the database, and run the same upgrade command
without stamping.

The schema checks do not prove that the backup contains all current data. The
operator must ensure the application was stopped and verify the backup process
and data completeness independently. Preserve the original and backup files.
The legacy backup schema is not supported by this baseline and must not be
imported or stamped. If the verifier reports an incompatible single-account
layout, preserve the original file and any backups. To start with an empty
application, migrate a separate new database path and point the app there.
Moving existing data from an incompatible layout requires a separately
reviewed conversion.

## LinkedIn post ownership

Revision `0002_connection_ownership` adds SQLite triggers that reject posts
whose `connection_id` belongs to another user, including ownership-changing
updates. Before installing the triggers, the migration checks for posts whose
connection is missing or belongs to a different user and aborts without
changing the schema if any are found. Repair those records before retrying.

Connection deletion detaches associated posts by setting only `connection_id`
to `NULL`; the post and its `user_id` remain unchanged. This uses a delete
trigger alongside the existing single-column foreign key with
`ON DELETE SET NULL`; it deliberately avoids a composite `SET NULL` action
that could null the required post `user_id`. The triggers are migration-managed
and are not represented in SQLAlchemy model metadata.

Downgrading revision `0002_connection_ownership` removes the ownership
triggers without deleting post data, but also removes database-level protection
against cross-user references. Do not downgrade while relying on those guards.

## Immediate publishing submissions

Revision `0003_publish_submissions` adds nullable `submission_id` and
`submission_connection_id` columns to `linkedin_posts` and a unique index on
`(user_id, submission_id)`. The original connection ID stays with the
submission even after disconnect clears the post's connection reference.
Existing history and all four ownership triggers are preserved. Baseline
stamping compares the target and backup with the original `0001_baseline`
schema. Versioned schema checks use the current application metadata.

Only the request that creates the attempt may authorize dispatch. The database
checks that the connection still belongs to the user and transitions the
attempt from pending to publishing in one transaction. LinkedIn is contacted
after that transaction closes. Disconnect prevents dispatch when it wins that
transaction and cannot reliably recall an already-authorized or in-flight
request. An interrupted attempt stays identifiable in history and is never
automatically sent again. If an outcome write fails, the app retries that
database write once and shows the known result or uncertainty to the user.
Verify unresolved posts on LinkedIn before confirming a new submission.

Downgrading to `0002_connection_ownership` keeps post rows, their statuses,
and ownership triggers. It removes the submission index and both submission
columns, so old confirmation IDs can no longer protect those attempts from
replay. Stop the application before a downgrade and resolve outstanding
attempts before accepting further publishing requests.

## One-time scheduled publishing

Revision `0004_scheduled_publishing` extends `linkedin_posts` with the original
scheduled time, next eligible attempt time, attempt count, update time,
timezone, original confirmation fingerprint, claim ID, and claim expiry.
Scheduling and lease times are UTC Unix seconds. The existing publication
timestamp is still stored as a UTC SQLite timestamp. The migration adds
indexes for due work, expiring claims, and per-user schedules. Existing
publishing history, deduplication, and ownership triggers are preserved.

To try this on a disposable SQLite database in PowerShell, use a new path
and keep `DATABASE_PATH` and `MIGRATION_DATABASE_PATH` pointed at the same file.
Run these commands from the repository after installing `requirements.txt`.

```powershell
$scheduleDemoDirectory = Join-Path ([System.IO.Path]::GetTempPath()) ("linkedin-schedule-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $scheduleDemoDirectory | Out-Null
$env:DATABASE_PATH = Join-Path $scheduleDemoDirectory "demo.sqlite3"
$env:MIGRATION_DATABASE_PATH = $env:DATABASE_PATH
.\.venv\Scripts\python.exe -m alembic upgrade head
```

For a database already at `0003_publish_submissions`, stop the application
and worker, back up the database, and run the same upgrade against the explicit
migration target. For unversioned files, use the baseline workflow above.
Downgrading to `0003_publish_submissions` removes only the scheduling fields
and indexes when there are no scheduled rows. Alembic refuses the downgrade
if any scheduled history exists, including completed or cancelled posts.

Start the Flask dashboard and worker as separate processes with the same
database path and token-encryption key. The dashboard also needs the existing
Flask and OAuth configuration. In development, start the dashboard with
`.\.venv\Scripts\python.exe web_app.py`. In a second shell with the same
database settings, start the worker with one of these commands.

```powershell
.\.venv\Scripts\python.exe publish_worker.py
.\.venv\Scripts\python.exe publish_worker.py --poll-interval 10
.\.venv\Scripts\python.exe publish_worker.py --once
```

`PUBLISH_WORKER_POLL_SECONDS` defaults to 5 and accepts 1 through 300.
`--poll-interval` overrides it. `--once` drains due work and exits. If SQLite
is busy, the polling worker waits and tries again, while one-shot mode exits
with a nonzero status. A normal shutdown finishes the current job before
exiting. Starting Flask never starts the worker.

In the dashboard, choose **Schedule a post**, select an account, enter the
post text and local date and time, and confirm. The timezone defaults to UTC
and accepts IANA names such as `Asia/Kolkata`. A time skipped by a clock change
must be replaced. For a repeated time, choose the earlier or later occurrence.
The upcoming list shows the original time, current status, and retry timing.
Edit or cancel before the first dispatch authorization. A disconnected account
may be replaced on an eligible schedule. Final results appear in publishing
history.

The worker moves a due post from `scheduled` to `claimed` to `publishing`.
The claim lasts 60 seconds before authorization and can be reclaimed if it
expires. Dispatch authorization checks the current account, ownership, and
known token expiry. It commits before the HTTP request. A failed credential
check produces a reconnect message. An interrupted authorized dispatch becomes
`uncertain` after the 180-second result window. The worker never reclaims that
dispatch to send it again, even if a history update failed. Check LinkedIn
manually before scheduling another post when the result is uncertain.

Only an explicit HTTP 429 rejection retries automatically. Up to three total
attempts are allowed. The two backoff delays start at 15 and 30 minutes and
honor a longer valid `Retry-After` up to 24 hours. If LinkedIn requests a
longer delay, the post is marked failed. Timeouts, unrecognized responses, and
server errors are uncertain. Known rejections are recorded as failed, with
reconnect guidance for authorization or permission failures. A failed outcome
write is retried locally once.

To demonstrate the dashboard-to-worker flow without sending a live post, run
the automated integration test. It creates and migrates its own temporary file
and replaces the LinkedIn call with a mock.

```powershell
.\.venv\Scripts\python.exe -B -m unittest test_scheduling.DashboardSchedulingTests -v
```

For eventual production use, run the worker under a process supervisor and
give Flask and its workers access to the same persistent SQLite file and
encryption key. Monitor failed and uncertain outcomes, queue delay, and SQLite
contention. SQLite is suitable for a shared local filesystem and short write
transactions. Multi-host deployment requires a shared database architecture.
Keep host clocks synchronized and time zone data current. This release handles
one-time text posts. It does not refresh tokens automatically or expose
scheduling through MCP.

## Downgrades

Downgrading the baseline drops `linkedin_posts`, `linkedin_connections`, and
`users`; all data in those tables is destroyed. Do not downgrade a
data-containing database unless a separate, verified backup exists and data
loss is explicitly intended.
