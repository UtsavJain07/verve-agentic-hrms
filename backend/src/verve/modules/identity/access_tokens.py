"""Personal access tokens: created, listed and revoked by their owner, verified on every MCP call.

A token is `vrv_pat_` followed by 43 URL-safe characters (32 random bytes). Only its SHA-256
hash is stored, never the token, and its text is shown once. A person holds at most 10 active
tokens, each with a name, one to six scopes and an expiry of 7, 30 or 90 days. A token stops
working when it expires, when its owner revokes it, and when its owner is deactivated, signed
out everywhere by an admin or changes their password. Verifying a token rebuilds its owner's
principal from their current role, so a role change applies to the next call.
"""

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import structlog
from sqlalchemy import ColumnElement, and_, func, not_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.tools import REGISTRY
from verve.ai.tools.base import Scope
from verve.core.clock import Clock
from verve.core.context import system_context
from verve.core.db import session_clock, transaction
from verve.core.errors import NotFound, Unauthorized, ValidationFailed
from verve.core.ids import IdFactory
from verve.core.pagination import (
    DEFAULT_LIMIT,
    Page,
    decode_cursor,
    key_text,
    key_uuid,
    page_of,
)
from verve.core.rls import system_role
from verve.core.security import (
    ACCESS_REJECTED,
    BEARER_CHALLENGE,
    Principal,
    Role,
    hash_refresh_token,
)
from verve.modules.audit import service as audit
from verve.modules.identity.models import PersonalAccessToken, RefreshToken, User
from verve.modules.identity.token_errors import ScopeNotAvailable, TokenLimit, TokenNameTaken
from verve.modules.identity.token_schemas import (
    AccessToken,
    AccessTokenCreate,
    CreatedAccessToken,
    TokenRevokedReason,
    TokenState,
)

TOKEN_PREFIX: Final = "vrv_pat_"  # noqa: S105 - the public prefix every token starts with
TOKEN_BYTES: Final = 32
DISPLAY_CHARS: Final = 8
MAX_ACTIVE: Final = 10
EXPIRY_DAYS: Final = (7, 30, 90)
# `last_used_at` is written at most once a minute, so busy clients do not write on every call.
TOUCH_EVERY: Final = timedelta(minutes=1)
# What a token looks like; anything else is refused without a query.
TOKEN_PATTERN: Final = re.compile(rf"{TOKEN_PREFIX}[A-Za-z0-9_-]{{43}}")
NOT_FOUND_MESSAGE: Final = "No such access token."
TOKENS_LISTING: Final = "access_tokens:created"
# Any id does for asking the registry what a role may use: it decides by role, and by whether
# there is an employee record (every person who signs in to the web app has one).
_SAMPLE_ID: Final = uuid.UUID(int=0)
_LOCK: Final = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")

log = structlog.get_logger(__name__)

__all__ = [
    "DISPLAY_CHARS",
    "EXPIRY_DAYS",
    "MAX_ACTIVE",
    "TOKEN_BYTES",
    "TOKEN_PATTERN",
    "TOKEN_PREFIX",
    "TOUCH_EVERY",
    "AccessTokenCreate",
    "TokenRevokedReason",
    "TokenState",
    "VerifiedToken",
    "available_scopes",
    "create_token",
    "expire_tokens",
    "list_tokens",
    "revoke_access_tokens",
    "revoke_token",
    "touch_token",
    "verify_token",
]


@dataclass(frozen=True, slots=True)
class VerifiedToken:
    """A token that verified: whose it is and what it may do.

    Attributes:
        token_id: The token's id.
        user_id: Its owner's user id.
        scopes: What it may do.
        principal: Its owner as they are now (current role and employee record).
    """

    token_id: uuid.UUID
    user_id: uuid.UUID
    scopes: frozenset[Scope]
    principal: Principal


def available_scopes(role: Role) -> frozenset[Scope]:
    """Return the scopes a role may give a token: those with at least one tool open to it.

    A person of the role is taken to have an employee record, as everyone who signs in does.

    Args:
        role: The person's role.

    Returns:
        The scopes.
    """
    sample = Principal(user_id=_SAMPLE_ID, employee_id=_SAMPLE_ID, role=role)
    return frozenset(tool.scope for tool in REGISTRY.for_principal(sample))


async def create_token(
    session: AsyncSession,
    principal: Principal,
    body: AccessTokenCreate,
    *,
    clock: Clock,
    ids: IdFactory,
) -> CreatedAccessToken:
    """Create a token for the signed-in person and return its text, this once.

    Args:
        session: The person's session.
        principal: The person.
        body: The token's name, scopes and lifetime.
        clock: Business time: the token's creation and expiry.
        ids: New ids.

    Returns:
        The token's text and its record.

    Raises:
        Unauthorized: If the sign-in was ended, or the person was deactivated or given another
            role, since their access token was issued (401).
        ScopeNotAvailable: If a scope opens no tool to the person's role (422).
        ValidationFailed: If the scopes hold `hr.write` without `hr.read` (422).
        TokenLimit: If the person already holds 10 active tokens (409).
        TokenNameTaken: If another token of theirs that is not revoked has the name (409).
    """
    await _check_still_signed_in(session, principal)
    scopes = sorted(set(body.scopes))
    unavailable = [scope for scope in scopes if scope not in available_scopes(principal.role)]
    if unavailable:
        names = ", ".join(unavailable)
        raise ScopeNotAvailable(f"Your role cannot give a token these scopes: {names}.")
    if Scope.HR_WRITE in scopes and Scope.HR_READ not in scopes:
        raise ValidationFailed.for_field(
            "/body/scopes", "A token that makes HR changes also needs to read HR data (hr.read)."
        )
    now = clock.now()
    # Creations by the same person take turns, so the count and the name check hold.
    await session.execute(_LOCK, {"key": f"pat:{principal.user_id}"})
    active = await session.scalar(
        select(func.count())
        .select_from(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == principal.user_id, _active(now))
    )
    if (active or 0) >= MAX_ACTIVE:
        raise TokenLimit(
            f"You already have {MAX_ACTIVE} active tokens. Revoke one you no longer use first."
        )
    taken = await session.scalar(
        select(PersonalAccessToken.id).where(
            PersonalAccessToken.user_id == principal.user_id,
            PersonalAccessToken.revoked_at.is_(None),
            func.lower(PersonalAccessToken.name) == body.name.lower(),
        )
    )
    if taken is not None:
        raise TokenNameTaken(f"You already have a token named {body.name!r}. Choose another name.")
    token = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
    row = PersonalAccessToken(
        id=ids.new(),
        user_id=principal.user_id,
        name=body.name,
        prefix=token[: len(TOKEN_PREFIX) + DISPLAY_CHARS],
        token_hash=hash_refresh_token(token),
        scopes=[str(scope) for scope in scopes],
        expires_at=now + timedelta(days=body.expires_in_days),
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="access_token.created",
        entity_type="access_token",
        entity_id=row.id,
        after={
            "name": row.name,
            "prefix": row.prefix,
            "scopes": row.scopes,
            "expires_at": row.expires_at,
        },
    )
    log.info(
        "access_token.created",
        token_id=str(row.id),
        user_id=str(row.user_id),
        scopes=row.scopes,
        expires_in_days=body.expires_in_days,
    )
    return CreatedAccessToken(token=token, access_token=to_access_token(row, now))


async def _check_still_signed_in(session: AsyncSession, principal: Principal) -> None:
    """Refuse a sign-in that has ended, or a person deactivated or given another role since.

    Access tokens are checked without the database, so one can outlive its sign-in or its
    person's role by up to 15 minutes. A personal access token lives for months, so it is made
    only for a sign-in the database still holds.
    """
    user = await session.get(User, principal.user_id)
    if user is None or not user.is_active or user.role != principal.role:
        raise Unauthorized(ACCESS_REJECTED, headers=BEARER_CHALLENGE)
    if principal.session_id is None:
        return
    ended = await session.scalar(
        select(RefreshToken.id)
        .where(
            RefreshToken.family_id == principal.session_id,
            RefreshToken.revoked_at.is_not(None),
        )
        .limit(1)
    )
    if ended is not None:
        raise Unauthorized(ACCESS_REJECTED, headers=BEARER_CHALLENGE)


async def list_tokens(
    session: AsyncSession,
    principal: Principal,
    *,
    state: TokenState | None,
    cursor: str | None,
) -> Page[AccessToken]:
    """List the signed-in person's tokens, newest first, optionally in one state.

    Args:
        session: The person's session.
        principal: The person.
        state: Only tokens in this state.
        cursor: The previous page's `next_cursor`.

    Returns:
        One page of tokens.
    """
    now = session_clock(session).now()
    query = select(PersonalAccessToken).where(PersonalAccessToken.user_id == principal.user_id)
    if state is not None:
        query = query.where(_in_state(state, now))
    if cursor is not None:
        created, last_id = decode_cursor(cursor, TOKENS_LISTING, (_key_instant, key_uuid))
        query = query.where(
            or_(
                PersonalAccessToken.created_at < created,
                and_(PersonalAccessToken.created_at == created, PersonalAccessToken.id < last_id),
            )
        )
    rows = (
        await session.scalars(
            query.order_by(
                PersonalAccessToken.created_at.desc(), PersonalAccessToken.id.desc()
            ).limit(DEFAULT_LIMIT + 1)
        )
    ).all()
    page, next_cursor = page_of(
        rows, DEFAULT_LIMIT, TOKENS_LISTING, lambda row: [row.created_at.isoformat(), row.id]
    )
    return Page(items=[to_access_token(row, now) for row in page], next_cursor=next_cursor)


async def revoke_token(session: AsyncSession, principal: Principal, token_id: uuid.UUID) -> None:
    """Revoke one of the signed-in person's tokens; revoking it again changes nothing.

    Args:
        session: The person's session.
        principal: The person.
        token_id: The token.

    Raises:
        NotFound: If the person has no token of that id (another person's included).
    """
    row = await session.scalar(
        select(PersonalAccessToken)
        .where(PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == principal.user_id)
        .with_for_update()
    )
    if row is None:
        raise NotFound(NOT_FOUND_MESSAGE)
    if row.revoked_at is not None:
        return
    row.revoked_at = session_clock(session).now()
    row.revoked_reason = TokenRevokedReason.USER
    await session.flush()
    await audit.record(
        session,
        action="access_token.revoked",
        entity_type="access_token",
        entity_id=row.id,
        before={"revoked_at": None},
        after={"revoked_at": row.revoked_at, "revoked_reason": row.revoked_reason},
    )
    _log_revoked(row, TokenRevokedReason.USER)


async def revoke_access_tokens(
    session: AsyncSession, user_id: uuid.UUID, reason: TokenRevokedReason
) -> int:
    """Revoke every active token of a person, as the system, and audit it.

    Tokens past their expiry that the daily job has not marked yet are revoked too: none of
    them may come back.

    Args:
        session: The session making the change that ends the tokens; the revocation runs as
            the system within it, and the audit log names the context's user.
        user_id: The person.
        reason: Why: deactivation, an admin's sign-out everywhere or a password change.

    Returns:
        How many tokens were revoked.
    """
    async with system_role(session):
        now = session_clock(session).now()
        rows = (
            await session.scalars(
                select(PersonalAccessToken)
                .where(
                    PersonalAccessToken.user_id == user_id,
                    PersonalAccessToken.revoked_at.is_(None),
                )
                .order_by(PersonalAccessToken.id)
                .with_for_update()
            )
        ).all()
        for row in rows:
            row.revoked_at, row.revoked_reason = now, reason
        await session.flush()
        for row in rows:
            await audit.record(
                session,
                action="access_token.revoked",
                entity_type="access_token",
                entity_id=row.id,
                before={"revoked_at": None},
                after={"revoked_at": now, "revoked_reason": reason},
            )
            _log_revoked(row, reason)
    return len(rows)


async def verify_token(
    sessions: async_sessionmaker[AsyncSession], raw: str, *, clock: Clock
) -> VerifiedToken | None:
    """Return the token a bearer value names, if it is active and its owner may sign in.

    Args:
        sessions: The session factory; the lookup by hash runs as the system.
        raw: The bearer value.
        clock: Business time, for the expiry.

    Returns:
        The verified token, or `None` when the value is not a token, names no token, or names
        one that is revoked, expired or whose owner is inactive.
    """
    if TOKEN_PATTERN.fullmatch(raw) is None:
        return None
    async with transaction(sessions, system_context("mcp-token")) as session:
        found = (
            await session.execute(
                select(PersonalAccessToken, User.role, User.employee_id)
                .join(User, User.id == PersonalAccessToken.user_id)
                .where(
                    PersonalAccessToken.token_hash == hash_refresh_token(raw),
                    User.is_active.is_(True),
                )
            )
        ).one_or_none()
    if found is None:
        return None
    row, role, employee_id = found
    if row.revoked_at is not None or row.expires_at <= clock.now():
        return None
    return VerifiedToken(
        token_id=row.id,
        user_id=row.user_id,
        scopes=frozenset(Scope(scope) for scope in row.scopes),
        principal=Principal(user_id=row.user_id, employee_id=employee_id, role=role),
    )


async def touch_token(
    sessions: async_sessionmaker[AsyncSession],
    token_id: uuid.UUID,
    now: datetime,
) -> None:
    """Record a token's use, at most once a minute (`TOUCH_EVERY`).

    Args:
        sessions: The session factory; the write runs as the system, in its own transaction.
        token_id: The token.
        now: When it was used.
    """
    async with transaction(sessions, system_context("mcp-token")) as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(
                PersonalAccessToken.id == token_id,
                or_(
                    PersonalAccessToken.last_used_at.is_(None),
                    PersonalAccessToken.last_used_at <= now - TOUCH_EVERY,
                ),
            )
            .values(last_used_at=now)
            .execution_options(synchronize_session=False)
        )


async def expire_tokens(session: AsyncSession, when: datetime) -> int:
    """Mark the tokens past their expiry at `when` revoked as `expired`, and audit each.

    Rows another worker holds are skipped (`SKIP LOCKED`); the next run takes them.

    Args:
        session: A system session (the daily job's).
        when: The time the job was scheduled for.

    Returns:
        How many tokens were marked.
    """
    rows = (
        await session.scalars(
            select(PersonalAccessToken)
            .where(
                PersonalAccessToken.revoked_at.is_(None),
                PersonalAccessToken.expires_at <= when,
            )
            .order_by(PersonalAccessToken.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for row in rows:
        row.revoked_at, row.revoked_reason = when, TokenRevokedReason.EXPIRED
    await session.flush()
    for row in rows:
        await audit.record(
            session,
            action="access_token.expired",
            entity_type="access_token",
            entity_id=row.id,
            before={"revoked_at": None},
            after={"revoked_at": when, "revoked_reason": TokenRevokedReason.EXPIRED},
        )
        _log_revoked(row, TokenRevokedReason.EXPIRED)
    return len(rows)


def token_state(row: PersonalAccessToken, now: datetime) -> TokenState:
    """Return where a token stands at `now`: the daily job's `expired` mark reads as expired."""
    if row.revoked_reason == TokenRevokedReason.EXPIRED:
        return TokenState.EXPIRED
    if row.revoked_at is not None:
        return TokenState.REVOKED
    return TokenState.ACTIVE if row.expires_at > now else TokenState.EXPIRED


def to_access_token(row: PersonalAccessToken, now: datetime) -> AccessToken:
    """Return a token's record as its owner reads it: never its text or its hash."""
    return AccessToken(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        scopes=[Scope(scope) for scope in row.scopes],
        state=token_state(row, now),
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        revoked_reason=row.revoked_reason,
    )


def _log_revoked(row: PersonalAccessToken, reason: TokenRevokedReason) -> None:
    """Write a revocation's log line: the token's id and the reason, never the token."""
    log.info(
        "access_token.revoked", token_id=str(row.id), user_id=str(row.user_id), reason=reason.value
    )


def _active(now: datetime) -> ColumnElement[bool]:
    """Not revoked and not past its expiry."""
    return and_(PersonalAccessToken.revoked_at.is_(None), PersonalAccessToken.expires_at > now)


def _in_state(state: TokenState, now: datetime) -> ColumnElement[bool]:
    """The tokens in `state` at `now`, as `token_state` reads them."""
    marked_expired = PersonalAccessToken.revoked_reason == TokenRevokedReason.EXPIRED
    match state:
        case TokenState.ACTIVE:
            return _active(now)
        case TokenState.EXPIRED:
            return or_(
                marked_expired,
                and_(
                    PersonalAccessToken.revoked_at.is_(None),
                    PersonalAccessToken.expires_at <= now,
                ),
            )
        case TokenState.REVOKED:
            return and_(PersonalAccessToken.revoked_at.is_not(None), not_(marked_expired))


def _key_instant(value: object) -> datetime:
    """Cursor key parser for a creation time, as `datetime.isoformat` wrote it."""
    return datetime.fromisoformat(key_text(value))
