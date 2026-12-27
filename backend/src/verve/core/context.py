"""Who a database transaction acts for: the request context.

Every transaction carries a `RequestContext`. Row-level security reads it (see `core/rls.py`),
and the audit log records it. A request with a valid bearer token acts for that user. Work that
no user does directly, such as checking a password before anyone is signed in, running the seed
or a background job, uses an explicit `system_context(reason)`, which the database lets see and
change every row; the code that uses one audits what it did. What the assistant reads and changes
for someone runs in `agent_context(principal, run_id)`: as that person, on the `agent` channel,
with the run's id, which the audit log records beside every change. What an MCP client does with
a person's access token runs in `mcp_context(principal, token_id=...)`: as that person, on the
`mcp` channel, with the token's id, which the audit log records (and hashes) beside every change.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Final

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from verve.core.clock import Clock
from verve.core.config import Settings
from verve.core.errors import Unauthorized
from verve.core.security import (
    CLIENT_IP_HEADER,
    CLIENT_IP_SIGNATURE_HEADER,
    Principal,
    client_ip_clock,
    decode_access_token,
    verify_client_ip,
)

SYSTEM_ROLE: Final = "system"
SIGN_IN_REQUIRED: Final = "Sign in to use this endpoint: send an access token as a bearer token."
MCP_ONLY_MESSAGE: Final = "Only work on the mcp channel carries an access token's id."

_bearer = HTTPBearer(
    auto_error=False,
    bearerFormat="JWT",
    description="An access token from `POST /auth/login`, `/auth/persona` or `/auth/refresh`.",
)


class Channel(StrEnum):
    """Where a change came from: the web app, the AI agent, an MCP client or the system."""

    UI = "ui"
    AGENT = "agent"
    MCP = "mcp"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Who a transaction acts for, and where the request came from.

    Attributes:
        principal: The signed-in user, or `None` for system work.
        channel: Where the request came from.
        request_id: The request id, recorded in the audit log.
        client_ip: The caller's IP address, when known.
        system_reason: Why system work runs; set only by `system_context`.
        run_id: The assistant's run the work belongs to, recorded in the audit log.
        token_id: The personal access token an MCP client used, recorded in the audit log; set
            only on the `mcp` channel, as the audit log's own check requires.

    Raises:
        ValueError: If a token id is given on another channel than `mcp`.
    """

    principal: Principal | None
    channel: Channel
    request_id: str | None = None
    client_ip: str | None = None
    system_reason: str | None = None
    run_id: uuid.UUID | None = None
    token_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        # The audit log refuses such a row at commit; refusing it here names the caller.
        if self.token_id is not None and self.channel is not Channel.MCP:
            raise ValueError(MCP_ONLY_MESSAGE)

    @property
    def is_system(self) -> bool:
        """Whether the transaction runs as the system rather than as a user."""
        return self.system_reason is not None

    @property
    def database_role(self) -> str:
        """The role row-level security sees: `system`, the user's role, or empty (deny)."""
        if self.is_system:
            return SYSTEM_ROLE
        return "" if self.principal is None else self.principal.role.value

    @property
    def user_id(self) -> uuid.UUID | None:
        """The signed-in user's id, if any."""
        return None if self.principal is None else self.principal.user_id

    @property
    def employee_id(self) -> uuid.UUID | None:
        """The signed-in user's employee id, if any."""
        return None if self.principal is None else self.principal.employee_id


def system_context(
    reason: str,
    *,
    channel: Channel = Channel.SYSTEM,
    request_id: str | None = None,
    client_ip: str | None = None,
) -> RequestContext:
    """Return a context for work that no signed-in user does directly.

    Args:
        reason: Why the work runs, such as `seed` or `login`; kept for logs and debugging.
        channel: Where the work came from; sign-in endpoints pass `ui`.
        request_id: The request id, when the work serves a request.
        client_ip: The caller's IP address, when the work serves a request.

    Returns:
        A context whose database role is `system`. Whoever uses it audits what it changes.
    """
    return RequestContext(
        principal=None,
        channel=channel,
        request_id=request_id,
        client_ip=client_ip,
        system_reason=reason,
    )


def agent_context(
    principal: Principal, run_id: uuid.UUID, request_id: str | None = None
) -> RequestContext:
    """Return the context of the assistant's work for a person: their reads and their changes.

    Row-level security sees the person, never the system, so the assistant reads and changes
    exactly what that person may.

    Args:
        principal: The person the run works for.
        run_id: The run, recorded in the audit log with every change it makes.
        request_id: The request id, when the work serves a request.

    Returns:
        A context on the `agent` channel for `principal`.
    """
    return RequestContext(
        principal=principal, channel=Channel.AGENT, request_id=request_id, run_id=run_id
    )


def mcp_context(
    principal: Principal,
    *,
    token_id: uuid.UUID,
    request_id: str | None,
    client_ip: str | None,
) -> RequestContext:
    """Return the context of an MCP client's work for the person whose access token it holds.

    Row-level security sees the person, never the system, so the client reads and changes
    exactly what that person may (the token's scopes are checked before, by the MCP server).

    Args:
        principal: The person who created the token, as they are now.
        token_id: The token, recorded in the audit log with every change it makes.
        request_id: The request id of the MCP request.
        client_ip: The client's IP address, when known.

    Returns:
        A context on the `mcp` channel for `principal`.
    """
    return RequestContext(
        principal=principal,
        channel=Channel.MCP,
        request_id=request_id,
        client_ip=client_ip,
        token_id=token_id,
    )


def trusted_client_ip(request: Request) -> str | None:
    """Return the caller's IP address: the signed one from the web app, else the peer address.

    `X-Verve-Client-IP` is used only when `BFF_SHARED_SECRET` is set and the signature in
    `X-Verve-Client-IP-Signature` verifies; anything else falls back to the TCP peer.
    """
    settings: Settings = request.app.state.settings
    clock: Clock = client_ip_clock(settings.app_profile, request.app.state.clock)
    forwarded = request.headers.get(CLIENT_IP_HEADER)
    signature = request.headers.get(CLIENT_IP_SIGNATURE_HEADER)
    if settings.bff_shared_secret is not None and forwarded and signature:
        secret = settings.bff_shared_secret.get_secret_value()
        if verify_client_ip(forwarded, signature, secret=secret, clock=clock):
            return forwarded
    return request.client.host if request.client is not None else None


def request_id_of(request: Request) -> str | None:
    """Return the id the request middleware gave the request."""
    request_id: str | None = getattr(request.state, "request_id", None)
    return request_id


@dataclass(frozen=True, slots=True)
class Client:
    """Where a request without a signed-in user comes from, such as a sign-in.

    Attributes:
        ip: The trusted client IP address, if known.
        user_agent: The `User-Agent` header, if any.
        request_id: The request id.
    """

    ip: str | None
    user_agent: str | None
    request_id: str | None

    def context(self, reason: str) -> RequestContext:
        """Return the system context that work for this client runs in, from the web app."""
        return system_context(
            reason, channel=Channel.UI, request_id=self.request_id, client_ip=self.ip
        )


def get_client(request: Request) -> Client:
    """FastAPI dependency describing where the request comes from."""
    return Client(
        ip=trusted_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        request_id=request_id_of(request),
    )


ClientDep = Annotated[Client, Depends(get_client)]


async def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """FastAPI dependency: the user the bearer token speaks for.

    Raises:
        Unauthorized: If the token is missing, invalid or expired (with `WWW-Authenticate`).
    """
    if credentials is None:
        raise Unauthorized(SIGN_IN_REQUIRED, headers={"WWW-Authenticate": "Bearer"})
    secret: str = request.app.state.jwt_secret.get_secret_value()
    return decode_access_token(
        credentials.credentials, clock=request.app.state.clock, secret=secret
    )


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def get_context(request: Request, principal: CurrentPrincipal) -> RequestContext:
    """FastAPI dependency: the context of a signed-in user's request, from the web app."""
    return RequestContext(
        principal=principal,
        channel=Channel.UI,
        request_id=request_id_of(request),
        client_ip=trusted_client_ip(request),
    )


ContextDep = Annotated[RequestContext, Depends(get_context)]
