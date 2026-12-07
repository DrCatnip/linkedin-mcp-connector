# Database migrations

The application continues to use SQLite and its existing `DATABASE_PATH`
setting. Alembic is an explicit developer command; importing or starting
`web_app.py` does not run migrations.

Every Alembic command requires `MIGRATION_DATABASE_PATH` to be set explicitly
to a SQLite file path. Alembic does not use the application's `DATABASE_PATH`,
load `.env`, or fall back to the application's default database. Set an
absolute path to avoid ambiguity.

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
- `VERSIONED_MATCH` or `VERSIONED_MISMATCH`: a revision is recorded in
  Alembic's version table. Use `alembic current` to inspect it; run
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

The schema checks do not prove that the backup contains all current data. The
operator must ensure the application was stopped and verify the backup process
and data completeness independently. Preserve the original and backup files.
The legacy backup schema is not supported by this baseline and must not be
imported or stamped.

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

## Downgrades

Downgrading the baseline drops `linkedin_posts`, `linkedin_connections`, and
`users`; all data in those tables is destroyed. Do not downgrade a
data-containing database unless a separate, verified backup exists and data
loss is explicitly intended.
