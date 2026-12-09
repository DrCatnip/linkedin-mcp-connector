#!/usr/bin/env bash
# Disposable CI stack. Every network is internal and no host ports are published.
set -Eeuo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
scratch=$(mktemp -d)
export PUBLISHER_PROJECT="linkedin-prod-smoke-$$"
env_file="$scratch/production.env"
files=(-p "$PUBLISHER_PROJECT" --env-file "$env_file" -f "$root/compose.production.yaml" -f "$scratch/isolated.yaml")
compose=(docker compose "${files[@]}")
stack_configured=false
phase="preparing the disposable configuration"
trap 'printf "::error file=deploy/smoke-production.sh,line=%s::Production smoke failed during %s.\n" "$LINENO" "$phase" >&2' ERR

cleanup() {
    status=$?
    if $stack_configured; then
        if (( status )); then
            "${compose[@]}" logs --no-color || true
        fi
        "${compose[@]}" down --volumes --remove-orphans || true
    fi
    rm -rf -- "$scratch"
    exit "$status"
}
trap cleanup EXIT

pg_runtime=$(openssl rand -hex 24)
pg_owner=$(openssl rand -hex 24)
openssl rand -hex 24 > "$scratch/pg-init"
bash "$root/deploy/db-tls.sh" "$scratch/db-tls" "$scratch/issuer"
age-keygen -o "$scratch/backup.agekey"
recipient=$(age-keygen -y "$scratch/backup.agekey")
cat > "$env_file" <<EOF
PUBLIC_HOSTNAME=publisher.example.test
ACME_EMAIL=ci@example.test
SETUP_CLIENT_CIDR=172.30.62.0/28
PUBLISHER_IMAGE=linkedin-publisher:$PUBLISHER_PROJECT
PG_TLS_DIR=$scratch/db-tls
PG_ADMIN_PASSWORD_FILE=$scratch/pg-init
DATABASE_URL=postgresql://publisher_app:$pg_runtime@db/publisher?sslmode=verify-full&sslrootcert=/run/publisher-ca/ca.crt
MIGRATION_DATABASE_URL=postgresql://publisher_owner:$pg_owner@db/publisher?sslmode=verify-full&sslrootcert=/run/publisher-ca/ca.crt
FLASK_SECRET_KEY=$(openssl rand -hex 32)
TOKEN_ENCRYPTION_KEY=$(python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
LINKEDIN_CLIENT_ID=synthetic-stage6b-id
LINKEDIN_CLIENT_SECRET=synthetic-stage6b-secret
EOF

# Retain the production site and proxy settings. CI issues only local test
# certificates and can neither reach an ACME provider nor publish remotely.
awk 'NR == 1 {print; print "    local_certs"; next} {print}' "$root/deploy/Caddyfile" > "$scratch/Caddyfile"
cat > "$scratch/isolated.yaml" <<EOF
networks:
  outbound:
    internal: true
  edge:
    internal: true
services:
  caddy:
    ports: !reset []
    volumes:
      - "$scratch/Caddyfile:/etc/caddy/Caddyfile:ro"
EOF

phase="validating the isolated Compose model"
"${compose[@]}" config --quiet
"${compose[@]}" config --format json | jq -e '
    ([.networks[] | .internal] | all) and
    ([.services[] | .ports // [] | length] | add == 0)
' >/dev/null
stack_configured=true

phase="building the application image"
"${compose[@]}" build web
phase="starting PostgreSQL"
"${compose[@]}" up -d --wait --wait-timeout 60 db
phase="bootstrapping PostgreSQL roles"
"${compose[@]}" exec -T --user postgres db psql -X -w -U postgres -d publisher -f /opt/publisher/bootstrap.sql
"${compose[@]}" exec -T --user postgres db psql -X -w -v ON_ERROR_STOP=1 -U postgres -d publisher <<SQL
ALTER ROLE publisher_app PASSWORD '$pg_runtime';
ALTER ROLE publisher_owner PASSWORD '$pg_owner';
SQL
phase="migrating PostgreSQL and granting application permissions"
"${compose[@]}" run --rm --no-deps migrate
"${compose[@]}" exec -T --user postgres db psql -X -w -U postgres -d publisher -f /opt/publisher/grant-runtime.sql
phase="validating Caddy and starting the application"
"${compose[@]}" run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
if ! "${compose[@]}" up -d --no-build --wait --wait-timeout 120 web worker caddy >"$scratch/startup.log" 2>&1; then
    "${compose[@]}" ps --all --format json >"$scratch/status.log" || true
    "${compose[@]}" logs --no-color --tail 12 web worker caddy >"$scratch/service.log" 2>&1 || true
    python3 - "$env_file" "$scratch/startup.log" "$scratch/status.log" "$scratch/service.log" <<'PY'
from pathlib import Path
from urllib.parse import urlsplit
import re
import sys

values = dict(line.split("=", 1) for line in Path(sys.argv[1]).read_text().splitlines())
secrets = {value for name, value in values.items() if "SECRET" in name or "KEY" in name}
secrets.update(urlsplit(values[name]).password for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL"))
for filename in sys.argv[2:]:
    message = Path(filename).read_text(errors="replace")
    for secret in secrets:
        if secret:
            message = message.replace(secret, "[redacted]")
    message = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", message)
    escaped = message[-2000:].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error file=deploy/smoke-production.sh::{Path(filename).name}: {escaped}")
PY
    exit 1
fi

phase="checking health and copying the test HTTPS CA"
"${compose[@]}" exec -T web python health_probe.py
"${compose[@]}" exec -T worker python publish_worker.py --healthcheck
"${compose[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt "$scratch/https-ca.crt"
chmod 644 "$scratch/https-ca.crt"
"${compose[@]}" cp "$scratch/https-ca.crt" web:/tmp/https-smoke-ca.crt

phase="probing HTTPS, setup access, and PostgreSQL TLS"
"${compose[@]}" exec -T web python - <<'PY'
from http.client import HTTPConnection, HTTPSConnection
from json import loads
import os
from pathlib import Path
import socket
import ssl

from psycopg import OperationalError
from saas_db import create_user
from database import get_connection
from config import postgres_url
import psycopg

hostname = "publisher.example.test"
assert os.getuid() != 0
assert not Path("/app/deploy").exists()
assert not list(Path("/app").glob(".env*"))

plain = HTTPConnection("caddy", 80, timeout=5)
plain.request("GET", "/", headers={"Host": hostname, "X-Forwarded-Proto": "https"})
redirect = plain.getresponse()
assert redirect.status == 308 and redirect.getheader("Location") == f"https://{hostname}/"
plain.close()

def request(path, headers=None):
    context = ssl.create_default_context(cafile="/tmp/https-smoke-ca.crt")
    conn = HTTPSConnection(hostname, context=context, timeout=5)
    conn._create_connection = lambda *args, **kwargs: socket.create_connection(("caddy", 443), 5)
    try:
        conn.request("GET", path, headers=headers or {})
        result = conn.getresponse()
        return result.status, result.read()
    finally:
        conn.close()

status, body = request("/health/live")
assert status == 200 and loads(body) == {"status": "ok"}
status, body = request("/health/ready")
assert status == 200 and loads(body) == {"status": "ready"}
assert request("/", {"X-Forwarded-Proto": "http", "Forwarded": "proto=http"})[0] == 200
assert request("/redirect?code=ci-oauth-query-sentinel&state=synthetic")[0] in (302, 400)
assert request("/health/live?secret=ci-access-query-sentinel", {"Cookie": "ci-cookie-sentinel"})[0] == 200

dsn = postgres_url(required=True).set(drivername="postgresql").render_as_string(hide_password=False)
with get_connection() as db:
    assert db.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()["ssl"]
    assert not db.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()["rolsuper"]
    assert not db.execute(
        "SELECT has_table_privilege(current_user, 'alembic_version', 'UPDATE') AS writable"
    ).fetchone()["writable"]
for overrides in (
    {"sslmode": "disable"},
    {"host": "wrong.example.test", "hostaddr": socket.gethostbyname("db")},
):
    try:
        with psycopg.connect(dsn, connect_timeout=5, **overrides):
            raise AssertionError("Accepted an insecure database connection")
    except OperationalError:
        pass

create_user("synthetic-smoke@example.test", "unused-ci-password-hash")
PY

phase="probing direct Gunicorn forwarding"
"${compose[@]}" exec -T worker python - <<'PY'
from http.client import HTTPConnection
from json import loads

conn = HTTPConnection("web", 8000, timeout=5)
conn.request("GET", "/", headers={"Host": "publisher.example.test", "X-Forwarded-Proto": "https"})
response = conn.getresponse()
assert response.status == 400 and loads(response.read()) == {"error": "https_required"}
conn.close()
PY

phase="checking service logs for test sentinels"
if "${compose[@]}" logs --no-color caddy web | grep -E 'ci-(oauth-query|access-query|cookie)-sentinel'; then
    printf '%s\n' 'Sensitive sentinel reached service logs.' >&2
    exit 1
fi

# Exercise the operator backup and restore commands, including age decryption.
phase="creating the encrypted backup and testing restore"
archive=$(bash "$root/deploy/ops.sh" "$env_file" backup "$scratch/backups" "$recipient")
bash "$root/deploy/ops.sh" "$env_file" restore-test "$archive" "$scratch/backup.agekey" |
    grep -F 'Restored user rows: 1'

phase="verifying graceful service shutdown"
"${compose[@]}" stop -t 30 caddy worker web
for service in caddy worker web; do
    container=$("${compose[@]}" ps --all --quiet "$service")
    [[ $(docker inspect "$container" --format '{{.State.Status}} {{.State.ExitCode}}') == "exited 0" ]]
done
"${compose[@]}" logs --no-color worker | grep -F '"event": "worker_stopped"'
printf '%s\n' 'Production HTTPS, isolated networking, database TLS, encrypted restore, and graceful shutdown passed.'
