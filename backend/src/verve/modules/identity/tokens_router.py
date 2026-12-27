"""Routes of personal access tokens, under `/me/tokens` (permission `mcp.token.manage`).

Every role holds the permission: each person manages their own tokens, and nobody else's.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from verve.core.clock import ClockDep
from verve.core.db import SessionDep, session_ids
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import CursorQuery, Page
from verve.core.permissions import Permission, require
from verve.core.ratelimit import Limit, RateLimiterDep
from verve.core.security import Principal
from verve.modules.identity import access_tokens
from verve.modules.identity.token_schemas import (
    AccessToken,
    AccessTokenCreate,
    CreatedAccessToken,
    TokenState,
)

CREATE_LIMIT: Final = 10
CREATE_WINDOW: Final = timedelta(hours=1)

router = APIRouter(prefix="/me/tokens", tags=["mcp"])

TokenOwner = Annotated[Principal, require(Permission.MCP_TOKEN_MANAGE)]


async def _creations_allowed(owner: TokenOwner, limiter: RateLimiterDep) -> None:
    """Count a creation against the person's limit; 429 before anything is created."""
    await limiter.check(
        Limit("tokens:create:user", str(owner.user_id), CREATE_LIMIT, CREATE_WINDOW)
    )


@router.get("", name="list_access_tokens")
async def list_access_tokens(
    owner: TokenOwner,
    session: SessionDep,
    state: Annotated[TokenState | None, Query(description="Only tokens in this state.")] = None,
    cursor: CursorQuery = None,
) -> Page[AccessToken]:
    """List your personal access tokens, newest first."""
    return await access_tokens.list_tokens(session, owner, state=state, cursor=cursor)


@router.post(
    "",
    name="create_access_token",
    status_code=HTTPStatus.CREATED,
    response_model=CreatedAccessToken,
    dependencies=[Depends(_creations_allowed)],
)
async def create_access_token(
    body: AccessTokenCreate,
    owner: TokenOwner,
    session: SessionDep,
    idempotency: IdempotencyDep,
    clock: ClockDep,
) -> CreatedAccessToken | JSONResponse:
    """Create a personal access token for an MCP client; its text is in this response only.

    A retry with the same `Idempotency-Key` returns the stored response with `token: null`: the
    text is never stored. Ten tokens may be created an hour.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    created = await access_tokens.create_token(
        session, owner, body, clock=clock, ids=session_ids(session)
    )
    # The stored response never keeps the token's text.
    await idempotency.save(session, HTTPStatus.CREATED, created.model_copy(update={"token": None}))
    return created


@router.delete("/{token_id}", name="revoke_access_token", status_code=HTTPStatus.NO_CONTENT)
async def revoke_access_token(token_id: uuid.UUID, owner: TokenOwner, session: SessionDep) -> None:
    """Revoke one of your personal access tokens; revoking it again changes nothing."""
    await access_tokens.revoke_token(session, owner, token_id)
