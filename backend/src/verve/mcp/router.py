"""The MCP server's routes.

`mcp_router` is mounted without a prefix and left out of the OpenAPI schema: `POST /mcp` (the
transport), `GET` and `DELETE /mcp` (405: there is no stream and no session to end), and the
protected resource metadata at both well-known paths. Errors on `/mcp` are JSON-RPC error
objects, never RFC 9457 problems.

`api_router` serves Settings → AI connections under `/api/v1/me/mcp` (permission
`mcp.token.manage`): how to connect, and one's own recent calls.
"""

import uuid
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse

from verve.ai.tools.base import Scope
from verve.core.config import McpSettings
from verve.core.db import SessionDep
from verve.core.errors import NotFound
from verve.core.pagination import CursorQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.mcp import activity, prompts, transport
from verve.mcp.auth import METADATA_PATH, METADATA_ROOT_PATH, protected_resource_metadata
from verve.mcp.errors import McpError
from verve.mcp.protocol import INVALID_REQUEST
from verve.mcp.resources import POLICY_TEMPLATE, PROFILE_URI, TEAM_URI
from verve.mcp.schemas import McpCall, McpConnection, McpLimits, McpScopeInfo
from verve.mcp.server import SUPPORTED_VERSIONS
from verve.mcp.tools import SCOPES, tools_of_scope
from verve.mcp.transport import TOKEN_DAY_LIMIT, TOKEN_LIMIT
from verve.modules.identity.access_tokens import available_scopes

MCP_PATH: Final = "/mcp"
NOT_ALLOWED_MESSAGE: Final = "Only POST is supported: this server keeps no stream and no session."
METADATA_OFF_MESSAGE: Final = "The MCP server is turned off."

mcp_router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/me/mcp", tags=["mcp"])

ConnectionOwner = Annotated[Principal, require(Permission.MCP_TOKEN_MANAGE)]


@mcp_router.post(MCP_PATH, name="mcp")
async def mcp(request: Request) -> Response:
    """Answer one MCP request."""
    return await transport.handle(request)


@mcp_router.api_route(MCP_PATH, methods=["GET", "DELETE"], name="mcp_not_allowed")
async def mcp_not_allowed() -> JSONResponse:
    """Refuse a stream (GET) or a session's end (DELETE): 405, allowing POST only."""
    error = McpError(
        INVALID_REQUEST,
        NOT_ALLOWED_MESSAGE,
        status=HTTPStatus.METHOD_NOT_ALLOWED,
        headers={"Allow": "POST"},
    )
    return transport.error_response(error, None)


@mcp_router.get(METADATA_PATH, name="mcp_resource_metadata")
@mcp_router.get(METADATA_ROOT_PATH, name="mcp_resource_metadata_root")
async def mcp_resource_metadata(request: Request) -> JSONResponse:
    """Return the protected resource metadata of the MCP endpoint."""
    settings: McpSettings = request.app.state.settings
    if not settings.mcp_enabled:
        raise NotFound(METADATA_OFF_MESSAGE)
    return JSONResponse(protected_resource_metadata(settings).model_dump(mode="json"))


@api_router.get("", name="get_mcp_connection")
async def get_mcp_connection(owner: ConnectionOwner, request: Request) -> McpConnection:
    """Return what you need to connect an MCP client: the URL, revisions, scopes and limits.

    The scopes list the tools each opens to you, and whether you may give a token that scope.
    """
    settings: McpSettings = request.app.state.settings
    allowed = available_scopes(owner.role)
    return McpConnection(
        url=settings.mcp_url,
        protocol_versions=list(SUPPORTED_VERSIONS),
        scopes=[
            McpScopeInfo(
                scope=scope,
                label=SCOPES[scope].label,
                description=SCOPES[scope].description,
                tools=tools_of_scope(owner.role, scope),
                available=scope in allowed,
            )
            for scope in Scope
        ],
        resources=[PROFILE_URI, TEAM_URI, POLICY_TEMPLATE],
        prompts=list(prompts.PROMPTS),
        limits=McpLimits(per_minute=TOKEN_LIMIT, per_day=TOKEN_DAY_LIMIT),
    )


@api_router.get("/activity", name="list_mcp_activity")
async def list_mcp_activity(
    owner: ConnectionOwner,
    session: SessionDep,
    token_id: Annotated[
        uuid.UUID | None, Query(description="Only calls made with this token.")
    ] = None,
    cursor: CursorQuery = None,
) -> Page[McpCall]:
    """List your own recent MCP calls, newest first; never their arguments or results."""
    return await activity.list_calls(session, owner, token_id=token_id, cursor=cursor)
