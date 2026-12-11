#!/usr/bin/env bash
set -euo pipefail
umask 077

# A fresh cluster, a private socket, and an isolated container. This command
# accepts an archive on stdin and has no option for targeting another database.
scratch=$(mktemp -d /tmp/publisher-restore.XXXXXXXX)
trap 'pg_ctl -D "$scratch/data" -m fast -w stop >/dev/null 2>&1 || true' EXIT

initdb -D "$scratch/data" --username=postgres --auth-local=peer --auth-host=reject \
    --locale=C --encoding=UTF8 --no-sync >/dev/null
pg_ctl -D "$scratch/data" -l "$scratch/server.log" -w start \
    -o "-c listen_addresses='' -c unix_socket_directories=$scratch" >/dev/null

export PGHOST="$scratch" PGUSER=postgres
createdb restored_publisher
pg_restore --dbname=restored_publisher --no-owner --no-privileges \
    --exit-on-error --single-transaction

psql -X -A -t -v ON_ERROR_STOP=1 -d restored_publisher <<'SQL'
DO $check$
BEGIN
    IF (SELECT count(*) FROM public.alembic_version) <> 1
       OR to_regclass('public.users') IS NULL
       OR to_regclass('public.linkedin_connections') IS NULL
       OR to_regclass('public.mcp_oauth_codes') IS NULL
       OR to_regclass('public.mcp_access_tokens') IS NULL
       OR to_regclass('public.mcp_action_approvals') IS NULL
       OR to_regclass('public.billing_subscriptions') IS NULL
       OR to_regclass('public.billing_payments') IS NULL
       OR to_regclass('public.billing_webhook_events') IS NULL
       OR to_regclass('public.publishing_usage') IS NULL
       OR ((SELECT version_num FROM public.alembic_version) = '0004_pg_launch_security' AND (
           to_regclass('public.mcp_refresh_families') IS NULL
           OR to_regclass('public.mcp_refresh_tokens') IS NULL
           OR to_regclass('public.mcp_family_access') IS NULL
           OR to_regclass('public.account_security') IS NULL
           OR to_regclass('public.security_rate_limits') IS NULL
           OR to_regclass('public.retained_financial_records') IS NULL
           OR to_regclass('public.payment_event_inbox') IS NULL
           OR to_regclass('public.financial_review_events') IS NULL
       ))
       OR NOT EXISTS (
           SELECT FROM pg_constraint
           WHERE conrelid = 'public.linkedin_posts'::regclass
             AND conname = 'fk_posts_owned_connection'
             AND contype = 'f' AND confdeltype = 'n' AND convalidated
       )
    THEN
        RAISE EXCEPTION 'Restored publisher schema or ownership constraint did not validate';
    END IF;
END
$check$;
SELECT 'Restored user rows: ' || count(*) FROM public.users;
SELECT 'Restored billing rows: ' || (SELECT count(*) FROM public.billing_subscriptions)
    || '/' || (SELECT count(*) FROM public.billing_payments)
    || '/' || (SELECT count(*) FROM public.billing_webhook_events)
    || '/' || (SELECT count(*) FROM public.publishing_usage);
SELECT to_regclass('public.mcp_refresh_families') IS NOT NULL AS stage9 \gset
\if :stage9
SELECT 'Restored security rows: ' || (SELECT count(*) FROM public.mcp_refresh_families)
    || '/' || (SELECT count(*) FROM public.retained_financial_records)
    || '/' || (SELECT count(*) FROM public.financial_review_events);
\endif
SQL
printf '%s\n' 'Disposable restore finished; publisher schema and ownership constraint verified.'
