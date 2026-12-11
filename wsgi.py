"""Gunicorn entry point for the production dashboard."""

import logging
from urllib.parse import urlsplit

from flask import request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from config import ConfigurationError, load_config, log_level, postgres_url, web_server_settings
from operational_health import log_event
from saas_db import check_database_readiness
from database import DATABASE_ERRORS


def configure_production(app, settings):
    app.config.update(settings)
    app.config.update(
        DEBUG=False,
        TESTING=False,
        MAX_CONTENT_LENGTH=65_536,
        TRUSTED_HOSTS=[urlsplit(settings["LINKEDIN_REDIRECT_URI"]).hostname],
    )

    @app.before_request
    def require_https():
        if request.endpoint not in ("liveness", "readiness") and not request.is_secure:
            return {"error": "https_required"}, 400
        return None

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.errorhandler(Exception)
    def production_error(error):
        if isinstance(error, HTTPException):
            return {"error": "request_failed"}, error.code or 500
        if isinstance(error, DATABASE_ERRORS):
            log_event(app.logger, logging.WARNING, "web_database_unavailable")
            return {"error": "temporarily_unavailable"}, 503
        log_event(app.logger, logging.ERROR, "web_request_failed")
        return {"error": "request_failed"}, 500

    return app


def use_trusted_client_address(app, proxies):
    original = app.wsgi_app
    forwarded = ProxyFix(original, x_for=1, x_proto=0, x_host=0, x_port=0, x_prefix=0)

    def route(environ, start_response):
        handler = forwarded if environ.get("REMOTE_ADDR") in proxies else original
        return handler(environ, start_response)

    app.wsgi_app = route


def create_app():
    settings = load_config()
    if settings["APP_ENV"] != "production":
        raise ConfigurationError("The production web entry point requires APP_ENV=production.")
    postgres_url(required=True)
    logging.basicConfig(level=log_level(), format="%(message)s")
    from web_app import app

    configured = configure_production(app, settings)
    use_trusted_client_address(configured, set(web_server_settings()["forwarded_allow_ips"].split(",")))
    try:
        check_database_readiness()
    except (*DATABASE_ERRORS, RuntimeError):
        # Start the HTTP service so liveness remains visible and readiness can recover.
        log_event(app.logger, logging.WARNING, "web_started_database_not_ready")
    else:
        log_event(app.logger, logging.INFO, "web_started")
    return configured
