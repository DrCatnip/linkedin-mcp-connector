FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade \
        libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
        libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 \
        openssl-provider-legacy=3.5.10-1~deb13u1 \
    && rm -rf /var/lib/apt/lists/*

FROM base AS dependencies
COPY requirements.production.lock /tmp/requirements.production.lock
RUN printf '%s\n' 'pip==26.3.1 --hash=sha256:5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb' >/tmp/pip.lock \
    && python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/pip.lock \
    && python -m venv --without-pip /opt/publisher-venv \
    && python -m pip --python /opt/publisher-venv install --no-cache-dir --no-compile \
        --require-hashes --only-binary=:all: -r /tmp/requirements.production.lock \
    && python -m pip --python /opt/publisher-venv check

FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/vite.config.ts frontend/tsconfig.json ./
COPY frontend/src/ src/
RUN npm run build

FROM base AS runtime

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/publisher-venv/bin:$PATH
WORKDIR /app
RUN /usr/local/bin/python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip \
    && groupadd --system publisher \
    && useradd --system --gid publisher --no-create-home publisher
COPY --from=dependencies /opt/publisher-venv /opt/publisher-venv

COPY alembic.ini config.py database.py db_models.py gunicorn.conf.py health_probe.py \
    linkedin_client.py migration_safety.py operational_health.py publish_worker.py \
    mcp_store.py remote_oauth.py remote_dashboard.py remote_mcp.py stage7_schema.py \
    billing.py billing_admin.py billing_dashboard.py entitlements.py payment_provider.py stage8_schema.py \
    launch_web.py security_controls.py payment_inbox.py stage9_schema.py operator_tools.py \
    saas_db.py scheduling.py sqlite_database.py web_app.py web_entrypoint.py wsgi.py ./
COPY templates/ templates/
COPY --from=frontend /build/static/ui/ static/ui/
COPY migrations/ migrations/
COPY postgres_migrations/ postgres_migrations/
USER publisher
EXPOSE 8000
STOPSIGNAL SIGTERM
CMD ["python", "web_entrypoint.py"]
