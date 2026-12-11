import os
from datetime import timedelta
from ipaddress import ip_address
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

PROJECT_DIRECTORY = Path(__file__).resolve().parent
DEFAULT_DATABASE_PATH = PROJECT_DIRECTORY / "saas_connections.db"


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is invalid."""


def postgres_url(
    environ: Mapping[str, str] | None = None, *, required: bool = False
) -> URL | None:
    values = os.environ if environ is None else environ
    raw = values.get("DATABASE_URL", "").strip()
    if not raw:
        if required:
            raise ConfigurationError("A PostgreSQL DATABASE_URL is required.")
        return None
    try:
        url = make_url(raw)
        port = url.port
    except (ArgumentError, ValueError):
        raise ConfigurationError("DATABASE_URL must be a valid PostgreSQL URL.") from None
    if (
        url.drivername not in ("postgres", "postgresql", "postgresql+psycopg")
        or not all((url.host, url.database, url.username, url.password))
        or url.host.startswith("/") or "," in url.host
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ConfigurationError("DATABASE_URL must identify one PostgreSQL host, database and login.")
    if set(url.query) - {"sslmode", "sslrootcert"} or any(
        not isinstance(value, str) for value in url.query.values()
    ):
        raise ConfigurationError("DATABASE_URL accepts only sslmode and sslrootcert options.")
    mode = url.query.get("sslmode", "verify-full")
    local_simulation = values.get("LOCAL_PRODUCTION_SIMULATION") == "1"
    if mode != "verify-full" and not (
        mode == "disable" and local_simulation and url.host in {"db", "localhost", "127.0.0.1", "::1"}
    ):
        raise ConfigurationError("PostgreSQL connections require sslmode=verify-full.")
    return url.set(
        drivername="postgresql+psycopg", query={**url.query, "sslmode": mode}
    )


def resolve_database_path(value: str | None = None) -> Path:
    """Resolve a SQLite file path independently of the process CWD."""
    if value is None:
        return DEFAULT_DATABASE_PATH

    database_path = value.strip()
    parsed_path = urlparse(database_path)
    is_windows_drive_path = (
        len(parsed_path.scheme) == 1
        and len(database_path) >= 3
        and database_path[1] == ":"
        and database_path[2] in ("\\", "/")
    )
    is_url = bool(parsed_path.scheme) and not is_windows_drive_path
    if (
        not database_path
        or "\x00" in database_path
        or is_url
    ):
        raise ConfigurationError(
            "DATABASE_PATH must be a filesystem path for a SQLite database."
        )

    path = Path(database_path).expanduser()
    if not path.is_absolute():
        path = PROJECT_DIRECTORY / path
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        raise ConfigurationError(
            "DATABASE_PATH is not a valid filesystem path."
        ) from None


class BaseConfig:
    ENVIRONMENT = "base"
    SESSION_COOKIE_SECURE = False
    REQUIRE_LINKEDIN_CONFIG = False

    @classmethod
    def load(cls, environ: Mapping[str, str]) -> dict:
        secret_key = environ.get("FLASK_SECRET_KEY", "").strip()
        token_key = environ.get("TOKEN_ENCRYPTION_KEY", "").strip()
        missing = [
            name
            for name, value in (
                ("FLASK_SECRET_KEY", secret_key),
                ("TOKEN_ENCRYPTION_KEY", token_key),
            )
            if not value
        ]
        if missing:
            raise ConfigurationError(
                "Missing required environment variables: "
                + ", ".join(missing)
            )

        if secret_key.casefold().startswith(("replace-", "change-me")):
            raise ConfigurationError(
                "FLASK_SECRET_KEY must not use a placeholder value."
            )
        if secret_key == token_key:
            raise ConfigurationError(
                "FLASK_SECRET_KEY and TOKEN_ENCRYPTION_KEY must be different."
            )
        if cls.ENVIRONMENT == "production" and len(
            secret_key.encode("utf-8")
        ) < 32:
            raise ConfigurationError(
                "FLASK_SECRET_KEY must be at least 32 bytes in production."
            )

        try:
            Fernet(token_key.encode("ascii"))
        except (UnicodeEncodeError, ValueError):
            raise ConfigurationError(
                "TOKEN_ENCRYPTION_KEY must be a valid Fernet key."
            ) from None

        try:
            session_lifetime_hours = int(
                environ.get("SESSION_LIFETIME_HOURS", "12")
            )
        except ValueError:
            raise ConfigurationError(
                "SESSION_LIFETIME_HOURS must be an integer from 1 to 720."
            ) from None
        if not 1 <= session_lifetime_hours <= 720:
            raise ConfigurationError(
                "SESSION_LIFETIME_HOURS must be an integer from 1 to 720."
            )

        client_id = environ.get("LINKEDIN_CLIENT_ID", "").strip()
        client_secret = environ.get("LINKEDIN_CLIENT_SECRET", "").strip()
        redirect_uri = environ.get("LINKEDIN_REDIRECT_URI", "").strip()

        if cls.REQUIRE_LINKEDIN_CONFIG:
            missing_linkedin = [
                name
                for name, value in (
                    ("LINKEDIN_CLIENT_ID", client_id),
                    ("LINKEDIN_CLIENT_SECRET", client_secret),
                    ("LINKEDIN_REDIRECT_URI", redirect_uri),
                )
                if not value
            ]
            if missing_linkedin:
                raise ConfigurationError(
                    "Missing required environment variables: "
                    + ", ".join(missing_linkedin)
                )
            if client_id == "your-linkedin-client-id" or client_secret == "your-linkedin-client-secret":
                raise ConfigurationError("Production OAuth credentials must replace the sample placeholders.")
            try:
                parsed_redirect = urlparse(redirect_uri)
                valid_redirect = (
                    parsed_redirect.scheme == "https"
                    and bool(parsed_redirect.hostname)
                    and not parsed_redirect.username
                    and not parsed_redirect.password
                    and not parsed_redirect.query
                    and not parsed_redirect.fragment
                    and parsed_redirect.path == "/redirect"
                )
                parsed_redirect.port
            except ValueError:
                valid_redirect = False
            if not valid_redirect:
                raise ConfigurationError(
                    "LINKEDIN_REDIRECT_URI must be an HTTPS URL ending in /redirect in production."
                )
        elif not redirect_uri:
            redirect_uri = "http://127.0.0.1:3000/redirect"

        database_url = postgres_url(environ)
        database_path = None if database_url else resolve_database_path(environ.get("DATABASE_PATH"))

        return {
            "APP_ENV": cls.ENVIRONMENT,
            "SECRET_KEY": secret_key,
            "DATABASE_PATH": database_path,
            "DATABASE_BACKEND": "postgresql" if database_url else "sqlite",
            "LINKEDIN_CLIENT_ID": client_id or None,
            "LINKEDIN_CLIENT_SECRET": client_secret or None,
            "LINKEDIN_REDIRECT_URI": redirect_uri,
            "SESSION_COOKIE_HTTPONLY": True,
            "SESSION_COOKIE_SAMESITE": "Lax",
            "SESSION_COOKIE_SECURE": cls.SESSION_COOKIE_SECURE,
            "PERMANENT_SESSION_LIFETIME": timedelta(
                hours=session_lifetime_hours
            ),
            "SESSION_REFRESH_EACH_REQUEST": False,
        }


class DevelopmentConfig(BaseConfig):
    ENVIRONMENT = "development"


class ProductionConfig(BaseConfig):
    ENVIRONMENT = "production"
    SESSION_COOKIE_SECURE = True
    REQUIRE_LINKEDIN_CONFIG = True


CONFIGURATIONS = {
    DevelopmentConfig.ENVIRONMENT: DevelopmentConfig,
    ProductionConfig.ENVIRONMENT: ProductionConfig,
}


def load_worker_poll_seconds(value: str | None = None) -> int:
    if value is None:
        value = os.getenv("PUBLISH_WORKER_POLL_SECONDS", "5")
    try:
        seconds = int(value)
        if 1 <= seconds <= 300:
            return seconds
    except ValueError:
        pass
    raise ConfigurationError("Worker polling interval must be an integer from 1 to 300 seconds.")


def bounded_setting(name, default, minimum, maximum, environ=None):
    values = os.environ if environ is None else environ
    try:
        setting = int(values.get(name, str(default)))
        if minimum <= setting <= maximum:
            return setting
    except ValueError:
        pass
    raise ConfigurationError(f"{name} must be an integer from {minimum} to {maximum}.")


def web_server_settings(environ=None):
    values = os.environ if environ is None else environ
    try:
        host = ip_address(values.get("WEB_HOST", "127.0.0.1"))
        proxies = tuple(
            str(ip_address(value.strip()))
            for value in values.get("WEB_TRUSTED_PROXIES", "").split(",") if value.strip()
        )
        if any(ip_address(proxy).is_unspecified for proxy in proxies):
            raise ValueError
    except ValueError:
        raise ConfigurationError("WEB_HOST and WEB_TRUSTED_PROXIES must contain explicit IP addresses.") from None
    bind_host = f"[{host}]" if host.version == 6 else str(host)
    port = bounded_setting("WEB_PORT", 8000, 1, 65535, values)
    return {
        "bind": f"{bind_host}:{port}",
        "forwarded_allow_ips": ",".join(proxies),
        "workers": bounded_setting("WEB_WORKERS", 2, 1, 32, values),
        "timeout": bounded_setting("WEB_TIMEOUT_SECONDS", 60, 45, 300, values),
        "graceful_timeout": bounded_setting("WEB_GRACEFUL_SECONDS", 60, 45, 300, values),
    }


def log_level(environ=None):
    values = os.environ if environ is None else environ
    level = values.get("LOG_LEVEL", "INFO").upper()
    if level not in {"INFO", "WARNING", "ERROR"}:
        raise ConfigurationError("LOG_LEVEL must be INFO, WARNING, or ERROR.")
    return level


def load_config(environ: Mapping[str, str] | None = None) -> dict:
    """Load validated Flask settings for the selected APP_ENV."""
    values = os.environ if environ is None else environ
    environment = values.get("APP_ENV", "development").strip().casefold()
    config_class = CONFIGURATIONS.get(environment)
    if config_class is None:
        raise ConfigurationError(
            "APP_ENV must be either 'development' or 'production'."
        )
    return config_class.load(values)
