"""The MCP activity log: one row per authenticated call, kept 30 days.

A row names the token, the person, the method and its target (a tool or prompt name, or a
resource URI's template), how the call ended, how long it took and the client's name; never the
arguments, the result or the token. It is written in a short transaction of its own after the
request, so a refused or failed call is logged too. Each person reads their own.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, cast

from sqlalchemy import CursorResult, ForeignKey, and_, delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.models import Base, TextEnum
from verve.core.pagination import DEFAULT_LIMIT, Page, decode_cursor, key_text, key_uuid, page_of
from verve.core.security import Principal
from verve.mcp.schemas import McpCall, McpCallMethod, McpCallStatus
from verve.modules.identity.models import PersonalAccessToken

CALLS_KEPT: Final = timedelta(days=30)
TARGET_MAX: Final = 120
CLIENT_NAME_MAX: Final = 100
ERROR_CODE_MAX: Final = 60
PROTOCOL_MAX: Final = 20
CALLS_LISTING: Final = "mcp_calls:at"
# What a target may hold: names and URI templates, never free text.
TARGET_PATTERN: Final = re.compile(r"[a-z0-9_./:{}-]+")
CONTROL_CHARACTERS: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class McpCallRow(Base):
    """One MCP call, as `ai.mcp_calls` keeps it (append-only).

    Attributes:
        id: UUIDv7; also the run its tools and model calls carry.
        at: When it arrived.
        token_id: The token it used.
        user_id: The token's person.
        request_id: The HTTP request's id.
        method: The method.
        target: The tool or prompt name, or the resource URI's template.
        status: How it ended.
        error_code: The error's code, if it failed.
        action_id: The change it proposed or settled, if any.
        latency_ms: How long it took.
        protocol_version: The revision it spoke.
        client_name: The name the client gave itself.
        guard_flagged: Whether the screen flagged its arguments.
    """

    __tablename__ = "mcp_calls"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    at: Mapped[datetime]
    token_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.personal_access_tokens.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    request_id: Mapped[str]
    method: Mapped[McpCallMethod] = mapped_column(TextEnum(McpCallMethod))
    target: Mapped[str | None]
    status: Mapped[McpCallStatus] = mapped_column(TextEnum(McpCallStatus))
    error_code: Mapped[str | None]
    action_id: Mapped[uuid.UUID | None]
    latency_ms: Mapped[int]
    protocol_version: Mapped[str]
    client_name: Mapped[str | None]
    guard_flagged: Mapped[bool] = mapped_column(server_default="false")


@dataclass(frozen=True, slots=True)
class McpCallRecord:
    """One call, as the transport records it.

    Attributes:
        id: The call's id, which its tools and model calls carry as their run.
        at: When it arrived.
        token_id: The token it used.
        user_id: The token's person.
        request_id: The HTTP request's id.
        method: The method.
        target: The tool or prompt name, or the resource URI's template.
        status: How it ended.
        error_code: The error's code, if it failed.
        action_id: The change it proposed or settled, if any.
        latency_ms: How long it took.
        protocol_version: The revision it spoke.
        client_name: The name the client gave itself, control characters removed.
        guard_flagged: Whether the screen flagged its arguments.
    """

    id: uuid.UUID
    at: datetime
    token_id: uuid.UUID
    user_id: uuid.UUID
    request_id: str
    method: McpCallMethod
    target: str | None
    status: McpCallStatus
    error_code: str | None
    action_id: uuid.UUID | None
    latency_ms: int
    protocol_version: str
    client_name: str | None
    guard_flagged: bool = False


def safe_target(raw: str | None) -> str | None:
    """Return a target the log may keep: a name or a template, else nothing."""
    if raw is None or len(raw) > TARGET_MAX or TARGET_PATTERN.fullmatch(raw) is None:
        return None
    return raw


def safe_client_name(raw: str | None) -> str | None:
    """Return a client's self-declared name without control characters, at most 100 long."""
    if raw is None:
        return None
    cleaned = CONTROL_CHARACTERS.sub("", raw).strip()[:CLIENT_NAME_MAX]
    return cleaned or None


async def record_call(
    sessions: async_sessionmaker[AsyncSession],
    record: McpCallRecord,
) -> None:
    """Record one call, in a short transaction of its own, as the system.

    The row names its person; writing it as the system keeps the log whole when the person
    was deactivated during the call. Free text is made safe for the table's checks.

    Args:
        sessions: The session factory.
        record: The call.
    """
    async with transaction(sessions, system_context("mcp-activity")) as session:
        await session.execute(
            insert(McpCallRow).values(
                id=record.id,
                at=record.at,
                token_id=record.token_id,
                user_id=record.user_id,
                request_id=record.request_id,
                method=record.method,
                target=safe_target(record.target),
                status=record.status,
                error_code=None
                if record.error_code is None
                else record.error_code[:ERROR_CODE_MAX],
                action_id=record.action_id,
                latency_ms=max(record.latency_ms, 0),
                protocol_version=record.protocol_version[:PROTOCOL_MAX],
                client_name=safe_client_name(record.client_name),
                guard_flagged=record.guard_flagged,
            )
        )


async def list_calls(
    session: AsyncSession,
    principal: Principal,
    *,
    token_id: uuid.UUID | None,
    cursor: str | None,
) -> Page[McpCall]:
    """List the caller's own calls, newest first, optionally for one token.

    Args:
        session: The person's session.
        principal: The person.
        token_id: Only calls made with this token.
        cursor: The previous page's `next_cursor`.

    Returns:
        One page of calls.
    """
    query = (
        select(McpCallRow, PersonalAccessToken.name)
        .join(PersonalAccessToken, PersonalAccessToken.id == McpCallRow.token_id)
        .where(McpCallRow.user_id == principal.user_id)
    )
    if token_id is not None:
        query = query.where(McpCallRow.token_id == token_id)
    if cursor is not None:
        at, last_id = decode_cursor(cursor, CALLS_LISTING, (_key_instant, key_uuid))
        query = query.where(
            or_(McpCallRow.at < at, and_(McpCallRow.at == at, McpCallRow.id < last_id))
        )
    rows = (
        await session.execute(
            query.order_by(McpCallRow.at.desc(), McpCallRow.id.desc()).limit(DEFAULT_LIMIT + 1)
        )
    ).all()
    page, next_cursor = page_of(
        rows, DEFAULT_LIMIT, CALLS_LISTING, lambda row: [row[0].at.isoformat(), row[0].id]
    )
    return Page(items=[_call(row, name) for row, name in page], next_cursor=next_cursor)


async def prune_calls(session: AsyncSession, before: datetime) -> int:
    """Delete the calls recorded before `before`.

    Args:
        session: A system session (the nightly prune's).
        before: The cutoff.

    Returns:
        How many calls were deleted.
    """
    result = await session.execute(
        delete(McpCallRow).where(McpCallRow.at < before),
        execution_options={"synchronize_session": False},
    )
    # A DELETE returns a cursor result, which counts the rows it removed.
    return cast("CursorResult[*tuple[Any, ...]]", result).rowcount


def _call(row: McpCallRow, token_name: str) -> McpCall:
    return McpCall(
        id=row.id,
        at=row.at,
        token_id=row.token_id,
        token_name=token_name,
        method=row.method,
        target=row.target,
        status=row.status,
        error_code=row.error_code,
        latency_ms=row.latency_ms,
        client_name=row.client_name,
        action_id=row.action_id,
    )


def _key_instant(value: object) -> datetime:
    """Cursor key parser for a call's time, as `datetime.isoformat` wrote it."""
    return datetime.fromisoformat(key_text(value))
