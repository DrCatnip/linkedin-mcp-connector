"""OAuth registration policy and MCP SDK authorization persistence."""

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from anyio import to_thread
from mcp.server.auth.provider import AccessToken, AuthorizationCode, AuthorizeError, TokenError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

import mcp_store as store
import entitlements
from saas_db import get_connection

READ = "linkedin:read"
WRITE = "linkedin:write"
SCOPES = (READ, WRITE)
OPAQUE = re.compile(r"[A-Za-z0-9_-]{43}\Z", re.ASCII)
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z", re.ASCII)


@dataclass(frozen=True)
class RemoteSettings:
    issuer: str
    client_id: str
    redirect_uri: str
    client_secret: str = field(default="", repr=False)

    @property
    def resource(self):
        return self.issuer + "/mcp"

    @property
    def client_auth(self):
        return "client_secret_post" if self.client_secret else "none"

    @classmethod
    def from_env(cls, environ, *, production=False):
        issuer = environ.get("REMOTE_MCP_ORIGIN", "").strip()
        if not issuer:
            return None
        redirect = environ.get("REMOTE_MCP_REDIRECT_URI", "").strip()
        client_id = environ.get("REMOTE_MCP_CLIENT_ID", "").strip()
        secret = environ.get("REMOTE_MCP_CLIENT_SECRET", "")
        try:
            authority = urlsplit(issuer)
            callback = urlsplit(redirect)
            for url in (authority, callback):
                if (not url.hostname or url.username is not None or url.password is not None
                    or url.fragment or url.query or url.scheme not in ("http", "https")
                    or (url.scheme == "http" and (
                        production or url.hostname not in ("localhost", "127.0.0.1", "::1")
                    ))):
                    raise ValueError
                url.port
            if (issuer != f"{authority.scheme}://{authority.netloc}" or not callback.path
                or str(AnyUrl(redirect)) != redirect or authority.netloc != authority.netloc.lower()
                or not re.fullmatch(r"[A-Za-z0-9._~-]{3,128}", client_id)
                or (secret and len(secret) < 32)):
                raise ValueError
            if production and issuer + "/redirect" != environ.get("LINKEDIN_REDIRECT_URI"):
                raise ValueError
        except ValueError:
            raise ValueError("Remote MCP settings require a canonical origin and registered callback.") from None
        return cls(issuer, client_id, redirect, secret)

    def authorization_metadata(self):
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.issuer + "/authorize",
            "token_endpoint": self.issuer + "/token",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": list(SCOPES),
            "token_endpoint_auth_methods_supported": [self.client_auth],
            "authorization_response_iss_parameter_supported": True,
        }


class OAuthProvider:
    def __init__(self, settings):
        self.settings = settings

    async def get_client(self, client_id):
        settings = self.settings
        if client_id != settings.client_id:
            return None
        return OAuthClientInformationFull(
            client_id=client_id, redirect_uris=[AnyUrl(settings.redirect_uri)],
            grant_types=["authorization_code"], response_types=["code"],
            scope=" ".join(SCOPES), token_endpoint_auth_method=settings.client_auth,
            client_secret=settings.client_secret or None,
        )

    async def register_client(self, client_info):
        raise NotImplementedError

    async def authorize(self, client, params):
        settings = self.settings
        scopes = params.scopes or [READ]
        if params.resource != settings.resource:
            raise AuthorizeError("invalid_target")
        if READ not in scopes or not set(scopes) <= set(SCOPES):
            raise AuthorizeError("invalid_scope")
        if (not OPAQUE.fullmatch(params.code_challenge) or not params.redirect_uri_provided_explicitly
            or str(params.redirect_uri) != settings.redirect_uri):
            raise AuthorizeError("invalid_request")
        request_id = await to_thread.run_sync(
            store.begin_authorization, client.client_id, str(params.redirect_uri), params.state,
            params.code_challenge, settings.issuer, settings.resource, " ".join(sorted(set(scopes))),
        )
        return settings.issuer + "/integrations/mcp/consent/" + request_id

    async def load_authorization_code(self, client, authorization_code):
        if not OPAQUE.fullmatch(authorization_code):
            return None
        settings = self.settings
        row = await to_thread.run_sync(
            store.load_code, authorization_code, client.client_id, settings.issuer, settings.resource
        )
        if row is None or row["redirect_uri"] != settings.redirect_uri:
            return None
        return AuthorizationCode(
            code=authorization_code, client_id=client.client_id, code_challenge=row["challenge"],
            scopes=row["scope"].split(), expires_at=row["expires_at"], redirect_uri=AnyUrl(row["redirect_uri"]),
            redirect_uri_provided_explicitly=True, resource=row["resource"], subject=str(row["user_id"]),
        )

    async def exchange_authorization_code(self, client, authorization_code):
        settings = self.settings
        result = await to_thread.run_sync(
            store.exchange_code, authorization_code.code, client.client_id, settings.issuer, settings.resource
        )
        if result is None:
            raise TokenError("invalid_grant")
        token, scope = result
        return OAuthToken(access_token=token, token_type="Bearer", expires_in=store.ACCESS_TTL, scope=scope)

    async def load_access_token(self, token):
        if not OPAQUE.fullmatch(token):
            return None
        settings = self.settings
        row = await to_thread.run_sync(
            store.load_token, token, settings.client_id, settings.issuer, settings.resource
        )
        if row is None:
            return None
        if not await to_thread.run_sync(mcp_is_enabled, row["user_id"]):
            return None
        return AccessToken(
            token=token, client_id=settings.client_id, subject=str(row["user_id"]),
            resource=settings.resource, claims={"iss": settings.issuer},
            scopes=row["scope"].split(), expires_at=row["expires_at"],
        )

    async def load_refresh_token(self, client, refresh_token):
        return None

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise TokenError("unsupported_grant_type")

    async def revoke_token(self, token):
        raise NotImplementedError


def mcp_is_enabled(user_id):
    with get_connection() as db:
        _, plan, _ = entitlements.effective(db, user_id, entitlements.timestamp())
    return plan.mcp_access
