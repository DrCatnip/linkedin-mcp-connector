FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
# Apply the Bookworm updates identified in the native image audit.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade \
        bsdutils libc6 libc-bin libpam0g libpam-runtime libpam-modules libpam-modules-bin zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && groupadd --system publisher \
    && useradd --system --gid publisher --no-create-home publisher

COPY alembic.ini config.py database.py db_models.py gunicorn.conf.py health_probe.py \
    linkedin_client.py migration_safety.py operational_health.py publish_worker.py \
    mcp_store.py remote_oauth.py remote_dashboard.py remote_mcp.py stage7_schema.py \
    billing.py billing_admin.py billing_dashboard.py entitlements.py payment_provider.py stage8_schema.py \
    launch_web.py security_controls.py payment_inbox.py stage9_schema.py operator_tools.py \
    saas_db.py scheduling.py sqlite_database.py web_app.py web_entrypoint.py wsgi.py ./
COPY migrations/ migrations/
COPY postgres_migrations/ postgres_migrations/
USER publisher
EXPOSE 8000
STOPSIGNAL SIGTERM
CMD ["python", "web_entrypoint.py"]
