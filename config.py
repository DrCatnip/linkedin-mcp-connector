import os
from datetime import timedelta
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from cryptography.fernet import Fernet

PROJECT_DIRECTORY = Path(__file__).resolve().parent
DEFAULT_DATABASE_PATH = PROJECT_DIRECTORY / "saas_connections.db"


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is invalid."""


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
            try:
                parsed_redirect = urlparse(redirect_uri)
                valid_redirect = (
                    parsed_redirect.scheme == "https"
                    and bool(parsed_redirect.hostname)
                    and not parsed_redirect.username
                    and not parsed_redirect.password
                )
            except ValueError:
                valid_redirect = False
            if not valid_redirect:
                raise ConfigurationError(
                    "LINKEDIN_REDIRECT_URI must be an HTTPS URL in production."
                )
        elif not redirect_uri:
            redirect_uri = "http://127.0.0.1:3000/redirect"

        database_path = resolve_database_path(
            environ.get("DATABASE_PATH")
        )

        return {
            "APP_ENV": cls.ENVIRONMENT,
            "SECRET_KEY": secret_key,
            "DATABASE_PATH": database_path,
            "LINKEDIN_CLIENT_ID": client_id or None,
            "LINKEDIN_CLIENT_SECRET": client_secret or None,
            "LINKEDIN_REDIRECT_URI": redirect_uri,
            "SESSION_COOKIE_HTTPONLY": True,
            "SESSION_COOKIE_SAMESITE": "Lax",
            "SESSION_COOKIE_SECURE": cls.SESSION_COOKIE_SECURE,
            "PERMANENT_SESSION_LIFETIME": timedelta(
                hours=session_lifetime_hours
            ),
            "SESSION_REFRESH_EACH_REQUEST": True,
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
