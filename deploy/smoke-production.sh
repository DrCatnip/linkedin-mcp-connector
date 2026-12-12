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
REMOTE_MCP_ORIGIN=https://publisher.example.test
REMOTE_MCP_CLIENT_ID=synthetic-mcp
REMOTE_MCP_REDIRECT_URI=https://client.example.test/callback
PUBLISHER_IMAGE=${PUBLISHER_SMOKE_IMAGE:-linkedin-publisher:$PUBLISHER_PROJECT}
PUBLISHER_CADDY_IMAGE=${PUBLISHER_SMOKE_CADDY_IMAGE:-linkedin-publisher-caddy:$PUBLISHER_PROJECT}
PUBLISHER_POSTGRES_IMAGE=${PUBLISHER_SMOKE_POSTGRES_IMAGE:-linkedin-publisher-postgres:$PUBLISHER_PROJECT}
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

phase="building and checking the production images"
"${compose[@]}" build web db caddy
for service in web db; do
    image=$("${compose[@]}" config --format json | jq -er --arg service "$service" '.services[$service].image')
    docker run --rm --network none --entrypoint /bin/sh "$image" -ec '
        for package in libssl3t64 openssl openssl-provider-legacy; do
            test "$(dpkg-query --showformat="\${Version}" --show "$package")" = "3.5.10-1~deb13u1"
        done
        for package in libc6 libc-bin; do
            test "$(dpkg-query --showformat="\${Version}" --show "$package")" = "2.41-12+deb13u6"
        done
        if command -v postgres >/dev/null; then
            for package in libc-l10n locales; do
                test "$(dpkg-query --showformat="\${Version}" --show "$package")" = "2.41-12+deb13u6"
            done
        fi
    '
done
phase="checking the frontend runtime boundary"
"${compose[@]}" run --rm --no-deps --entrypoint /bin/sh web -ec '
    test -s /app/static/ui/app.js
    test -s /app/static/ui/app.css
    if command -v node >/dev/null || command -v npm >/dev/null; then
        echo "Node or npm found in the Python runtime image" >&2
        exit 1
    fi
    test ! -d /app/frontend/node_modules
'
phase="verifying the production image clearance check"
image_id() {
    local image
    image=$("${compose[@]}" config --format json | jq -er --arg service "$1" '.services[$service].image')
    docker image inspect --format '{{.Id}}' "$image"
}
clearance="$scratch/synthetic-image-clearance.json"
check_clearance() {
    PUBLISHER_IMAGE_CLEARANCE_FILE=$1 bash "$root/deploy/ops.sh" "$env_file" clearance-check
}
if check_clearance "$clearance"; then
    echo 'Missing clearance unexpectedly accepted' >&2
    exit 1
fi
jq -n --arg app "$(image_id web)" --arg db "$(image_id db)" --arg caddy "$(image_id caddy)" \
      --arg expires "$(date -u -d '+1 hour' +%FT%TZ)" '
    {approval_reference:"synthetic CI fixture", expires_at_utc:$expires,
     images:{application:$app, postgresql:$db, caddy:$caddy}}
' > "$clearance"
check_clearance "$clearance"
jq '.expires_at_utc = "2000-01-01T00:00:00Z"' "$clearance" > "$scratch/expired.json"
jq '.images.caddy = .images.application' "$clearance" > "$scratch/mismatched.json"
for invalid in "$scratch/expired.json" "$scratch/mismatched.json"; do
    if check_clearance "$invalid"; then
        echo 'Invalid clearance unexpectedly accepted' >&2
        exit 1
    fi
done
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
from http.cookies import SimpleCookie
from json import dumps, loads
from base64 import urlsafe_b64encode
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import socket
import ssl
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

from psycopg import OperationalError
from saas_db import create_user
from database import get_connection
from config import postgres_url
from werkzeug.security import generate_password_hash
import psycopg


def report_probe_failure(kind, _error, traceback):
    while traceback.tb_next is not None:
        traceback = traceback.tb_next
    print(f"::error file=deploy/smoke-production.sh::Native Python probe failed at input line {traceback.tb_lineno} ({kind.__name__}).",
          file=sys.stderr)


sys.excepthook = report_probe_failure
hostname = "publisher.example.test"
assert os.getuid() != 0
assert importlib.util.find_spec("pip") is None
assert importlib.util.find_spec("ensurepip") is None
assert not Path("/app/deploy").exists()
assert not list(Path("/app").glob(".env*"))

plain = HTTPConnection("caddy", 80, timeout=5)
plain.request("GET", "/", headers={"Host": hostname, "X-Forwarded-Proto": "https"})
redirect = plain.getresponse()
assert redirect.status == 308 and redirect.getheader("Location") == f"https://{hostname}/"
plain.close()

def exchange(path, headers=None, *, body=None):
    context = ssl.create_default_context(cafile="/tmp/https-smoke-ca.crt")
    conn = HTTPSConnection(hostname, context=context, timeout=5)
    conn._create_connection = lambda *args, **kwargs: socket.create_connection(("caddy", 443), 5)
    try:
        conn.request("GET" if body is None else "POST", path, body=body, headers=headers or {})
        result = conn.getresponse()
        return result.status, result.read(), result.headers
    finally:
        conn.close()


def request(path, headers=None):
    status, body, _ = exchange(path, headers)
    return status, body

status, body = request("/health/live")
assert status == 200 and loads(body) == {"status": "ok"}
status, body = request("/health/ready")
assert status == 200 and loads(body) == {"status": "ready"}
assert request("/", {"X-Forwarded-Proto": "http", "Forwarded": "proto=http"})[0] == 200
assert request("/redirect?code=ci-oauth-query-sentinel&state=synthetic")[0] == 404
assert request("/health/live?secret=ci-access-query-sentinel", {"Cookie": "ci-cookie-sentinel"})[0] == 200
status, body = request("/.well-known/oauth-protected-resource/mcp")
assert status == 200 and loads(body)["resource"] == f"https://{hostname}/mcp"
status, body = request("/.well-known/oauth-authorization-server")
assert status == 200 and loads(body)["code_challenge_methods_supported"] == ["S256"]
assert request("/mcp")[0] == 401
assert request("/mcp", {"Origin": "https://unexpected.example.test"})[0] == 403

dsn = postgres_url(required=True).set(drivername="postgresql").render_as_string(hide_password=False)
with get_connection() as db:
    assert db.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()["ssl"]
    assert not db.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()["rolsuper"]
    assert not db.execute(
        "SELECT has_table_privilege(current_user, 'alembic_version', 'UPDATE') AS writable"
    ).fetchone()["writable"]
    assert db.execute("SELECT XMLPARSE(DOCUMENT '<probe/>') IS DOCUMENT AS valid").fetchone()["valid"]
for overrides in (
    {"sslmode": "disable"},
    {"host": "wrong.example.test", "hostaddr": socket.gethostbyname("db")},
):
    try:
        with psycopg.connect(dsn, connect_timeout=5, **overrides):
            raise AssertionError("Accepted an insecure database connection")
    except OperationalError:
        pass

email = "synthetic-smoke@example.test"
password = "synthetic-ci-browser-password"
create_user(email, generate_password_hash(password))
issuer = f"https://{hostname}"
resource = issuer + "/mcp"
verifier = "a" * 48
callback = "https://client.example.test/callback"
cookies = SimpleCookie()


def browser(path, form=None):
    headers = {"Cookie": "; ".join(f"{name}={item.value}" for name, item in cookies.items())}
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Referer"] = issuer + path
    status, body, response_headers = exchange(path, headers, body=urlencode(form) if form else None)
    for value in response_headers.get_all("Set-Cookie", []):
        cookies.load(value)
    return status, body, response_headers


def csrf(page):
    return re.search(rb'name="csrf_token" value="([^"]+)"', page).group(1).decode()


code_query = urlencode({
    "client_id": "synthetic-mcp", "redirect_uri": callback, "resource": resource,
    "response_type": "code", "scope": "linkedin:read",
    "state": "ci-mcp-oauth-state-sentinel",
    "code_challenge_method": "S256",
    "code_challenge": urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
})
status, _, authorization = exchange("/authorize?" + code_query)
assert status == 302
consent = urlsplit(authorization["Location"]).path
assert consent.startswith("/integrations/mcp/consent/")
assert browser(consent)[0] == 302
for asset in ("/static/ui/app.css", "/static/ui/app.js"):
    status, data, _ = browser(asset)
    assert status == 200 and len(data) > 1000
status, body, headers = browser("/login")
assert status == 200
assert "form-action 'self';" in headers["Content-Security-Policy"]
assert "www.linkedin.com" not in headers["Content-Security-Policy"]
status, _, headers = browser("/login", {"csrf_token": csrf(body), "email": email, "password": password})
assert status == 302 and headers["Location"] == consent
# Keep the networked stack's provider gate closed. Exercise the explicit
# opt-in in a separate production app instance without following provider redirects.
from unittest.mock import patch
from wsgi import create_app

with patch.dict(os.environ, {"LINKEDIN_CONNECT_ENABLED": "true"}):
    linkedin_client = create_app().test_client()
    linkedin_login = linkedin_client.get("/login", base_url=issuer)
    assert linkedin_login.status_code == 200
    linkedin_sign_in = linkedin_client.post("/login", base_url=issuer, headers={"Referer": issuer + "/login"},
        data={"email": email, "password": password, "csrf_token": csrf(linkedin_login.data)})
    assert linkedin_sign_in.status_code == 302

    linkedin_path = "/connect/linkedin"
    linkedin_consent = linkedin_client.get(linkedin_path, base_url=issuer)
    assert linkedin_consent.status_code == 200
    assert ("form-action 'self' https://www.linkedin.com/oauth/v2/authorization;"
            in linkedin_consent.headers["Content-Security-Policy"])
    consent_headers = {"Referer": issuer + linkedin_path}
    assert linkedin_client.post(linkedin_path, base_url=issuer, headers=consent_headers,
        data={"consent": "yes"}).status_code == 400
    linkedin_redirect = linkedin_client.post(linkedin_path, base_url=issuer, headers=consent_headers,
        data={"consent": "yes", "csrf_token": csrf(linkedin_consent.data)})
    assert linkedin_redirect.status_code == 302
    target = urlsplit(linkedin_redirect.headers["Location"])
    assert (target.scheme, target.hostname, target.path) == (
        "https", "www.linkedin.com", "/oauth/v2/authorization"
    )
    assert parse_qs(target.query)["redirect_uri"] == [issuer + "/redirect"]

status, body, _ = browser(consent)
assert status == 200
assert browser(consent, {"approve": "yes"})[0] == 400
status, _, headers = browser(consent, {"approve": "yes", "csrf_token": csrf(body)})
assert status == 303
result = parse_qs(urlsplit(headers["Location"]).query)
assert result["iss"] == [issuer] and result["state"] == ["ci-mcp-oauth-state-sentinel"]
form = urlencode({
    "grant_type": "authorization_code", "client_id": "synthetic-mcp", "redirect_uri": callback,
    "resource": resource, "code_verifier": verifier, "code": result["code"][0],
})
form_headers = {"Content-Type": "application/x-www-form-urlencoded"}
status, body, _ = exchange("/token", form_headers, body=form)
assert status == 200
tokens = loads(body)
access_token = tokens["access_token"]
assert exchange("/token", form_headers, body=form)[0] == 400
assert exchange("/signup")[0] == 404
assert exchange("/sitemap.xml")[0] == 404
assert exchange("/legal/drafts")[0] == 404
headers = {
    "Authorization": f"Bearer {access_token}", "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json", "MCP-Protocol-Version": "2025-11-25",
}


def rpc(method, params):
    return exchange("/mcp", headers, body=dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))


status, body, _ = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                     "clientInfo": {"name": "synthetic-ci", "version": "1"}})
assert status == 200 and loads(body)["result"]["serverInfo"]["name"] == "LinkedIn Connector"
status, body, _ = rpc("tools/call", {"name": "preview_linkedin_post", "arguments": {"text": "Synthetic preview"}})
assert status == 200 and loads(body)["result"]["structuredContent"]["status"] == "preview"
status, body, _ = rpc("tools/call", {"name": "get_subscription_status", "arguments": {}})
assert status == 200 and loads(body)["result"]["structuredContent"]["plan"] == "free"
assert exchange("/billing/webhooks/razorpay", form_headers, body="synthetic")[0] == 404
refresh_form = urlencode({"grant_type": "refresh_token", "client_id": "synthetic-mcp",
                          "resource": resource, "refresh_token": tokens["refresh_token"]})
status, body, _ = exchange("/token", form_headers, body=refresh_form)
assert status == 200 and loads(body)["refresh_token"] != tokens["refresh_token"]
headers["Authorization"] = "Bearer " + loads(body)["access_token"]
assert rpc("tools/list", {})[0] == 200
assert exchange("/token", form_headers, body=refresh_form)[0] == 400
assert rpc("tools/list", {})[0] == 401
status, body, _ = browser("/integrations/mcp")
assert status == 200
assert browser("/integrations/mcp", {"csrf_token": csrf(body)})[0] == 303
assert rpc("tools/list", {})[0] == 401
print("Authenticated production MCP initialization, tool execution, code replay and revocation passed.")
PY

phase="probing direct web forwarding"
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
if "${compose[@]}" logs --no-color caddy web | grep -E 'ci-(oauth-query|access-query|cookie|mcp-oauth-state)-sentinel'; then
    printf '%s\n' 'Sensitive sentinel reached service logs.' >&2
    exit 1
fi

# Exercise the operator backup and restore commands, including age decryption.
phase="creating the encrypted backup and testing restore"
"${compose[@]}" exec -T --user postgres db psql -X -w -v ON_ERROR_STOP=1 -U postgres -d publisher <<'SQL'
BEGIN;
INSERT INTO public.billing_subscriptions
    (id, user_id, plan, state, open_slot, provider_plan, merchant_id, amount_minor, currency,
     plan_terms, created_at, paid_until, last_event_at, cancel_requested)
SELECT 'synthetic-backup', id, 'pro', 'active', 1, 'plan_Synthetic', 'acc_Synthetic', 29900, 'INR',
       '{"posts":100}', 1, 2, 1, 0 FROM public.users;
INSERT INTO public.billing_payments VALUES ('pay_SyntheticBackup', 'synthetic-backup', 29900, 'INR', 1, 2);
INSERT INTO public.billing_webhook_events VALUES ('synthetic-backup', 'synthetic', 'subscription.charged', 'payment_recorded', 1);
WITH fixture AS (
    INSERT INTO public.linkedin_posts (user_id, post_text, status)
    SELECT id, 'Synthetic restored history', 'published' FROM public.users RETURNING id, user_id
)
INSERT INTO public.publishing_usage (post_id, user_id, period_start) SELECT id, user_id, 0 FROM fixture;
INSERT INTO public.retained_financial_records
    (payment_id, provider_subscription, amount_minor, currency, plan, paid_at, retain_until)
VALUES ('pay_RetainedBackup', 'sub_Synthetic', 29900, 'INR', 'pro', 1, 2);
INSERT INTO public.financial_review_events
    (event_id, event_type, payment_ref, provider_ref, amount_minor, currency, received_at)
VALUES ('synthetic-review', 'refund.processed', 'pay_RetainedBackup', 'rfnd_Synthetic', 100, 'INR', 1);
COMMIT;
SQL
archive=$(bash "$root/deploy/ops.sh" "$env_file" backup "$scratch/backups" "$recipient")
bash "$root/deploy/ops.sh" "$env_file" restore-test "$archive" "$scratch/backup.agekey" |
    tee "$scratch/restore-results.txt"
grep -Fx 'Restored user rows: 1' "$scratch/restore-results.txt"
grep -Fx 'Restored billing rows: 1/1/1/1' "$scratch/restore-results.txt"
grep -Fx 'Restored security rows: 1/1/1' "$scratch/restore-results.txt"

phase="verifying graceful service shutdown"
"${compose[@]}" stop -t 30 caddy worker web
for service in caddy worker web; do
    container=$("${compose[@]}" ps --all --quiet "$service")
    state=$(docker inspect "$container" --format '{{.State.Status}} {{.State.ExitCode}}')
    if [[ $service == web ]]; then
        # Uvicorn re-raises the shutdown signal after the ASGI lifespan closes.
        [[ $state == "exited 0" || $state == "exited 143" ]]
        "${compose[@]}" logs --no-color web | grep -F 'Application shutdown complete.'
    else
        [[ $state == "exited 0" ]]
    fi
done
"${compose[@]}" logs --no-color worker | grep -F '"event": "worker_stopped"'
printf '%s\n' 'Production HTTPS, isolated networking, database TLS, encrypted restore, and graceful shutdown passed.'
