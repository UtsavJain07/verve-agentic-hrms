"""Authentication on `/mcp`: the bearer token, the 401 challenge and the resource metadata.

A client sends `Authorization: Bearer vrv_pat_…`. A missing, malformed, unknown, revoked or
expired token is HTTP 401 with a `WWW-Authenticate` challenge naming the metadata document, which
describes the resource and its scopes; it names no authorization server, since tokens are created
in Verve's own settings.
"""

from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.tools.base import Scope
from verve.core.clock import Clock
from verve.core.config import McpSettings
from verve.mcp.protocol import INVALID_REQUEST
from verve.modules.identity.access_tokens import VerifiedToken, verify_token

METADATA_PATH: Final = "/.well-known/oauth-protected-resource/mcp"
METADATA_ROOT_PATH: Final = "/.well-known/oauth-protected-resource"
BEARER_SCHEME: Final = "Bearer"
RESOURCE_NAME: Final = "Verve"
# Where a person creates a token and finds the client snippets, under PUBLIC_WEB_URL.
DOCUMENTATION_PATH: Final = "/app/settings/ai-connections"
# The JSON-RPC code of a 401: the request cannot be served as sent.
UNAUTHENTICATED_CODE: Final = INVALID_REQUEST
UNAUTHENTICATED_MESSAGE: Final = "A valid personal access token is required."


class ProtectedResourceMetadata(BaseModel):
    """The protected resource metadata document (RFC 9728), in its own snake_case names.

    Attributes:
        resource: The MCP endpoint.
        bearer_methods_supported: How the token is sent: the `Authorization` header only.
        scopes_supported: The six scopes.
        resource_name: The resource's name.
        resource_documentation: Where a person creates a token.
    """

    model_config = ConfigDict(frozen=True)

    resource: str
    bearer_methods_supported: list[str]
    scopes_supported: list[str]
    resource_name: str
    resource_documentation: str


def protected_resource_metadata(settings: McpSettings) -> ProtectedResourceMetadata:
    """Return the metadata document for this deployment's public addresses."""
    return ProtectedResourceMetadata(
        resource=settings.mcp_url,
        bearer_methods_supported=["header"],
        scopes_supported=[scope.value for scope in Scope],
        resource_name=RESOURCE_NAME,
        resource_documentation=f"{settings.public_web_url}{DOCUMENTATION_PATH}",
    )


def www_authenticate(settings: McpSettings) -> str:
    """Return the 401 challenge, naming the metadata document."""
    return f'{BEARER_SCHEME} resource_metadata="{settings.public_api_url}{METADATA_PATH}"'


def bearer_token(authorization: str | None) -> str | None:
    """Return the token of an `Authorization: Bearer …` header.

    Args:
        authorization: The header, if sent.

    Returns:
        The token's text, or `None` without a header, with another scheme or with no token.
    """
    if authorization is None:
        return None
    scheme, _, value = authorization.strip().partition(" ")
    token = value.strip()
    if scheme.lower() != BEARER_SCHEME.lower() or not token:
        return None
    return token


async def authenticate(
    sessions: async_sessionmaker[AsyncSession],
    authorization: str | None,
    *,
    clock: Clock,
) -> VerifiedToken | None:
    """Verify a request's bearer token.

    Args:
        sessions: The application's sessions.
        authorization: The `Authorization` header, if sent.
        clock: Business time, against which expiry is judged.

    Returns:
        The verified token, or `None` when the request is unauthenticated.
    """
    token = bearer_token(authorization)
    if token is None:
        return None
    return await verify_token(sessions, token, clock=clock)
