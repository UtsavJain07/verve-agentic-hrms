"""Sign-in and sessions: password and persona sign-in, token refresh, sign-out, password change.

A session is a family of refresh tokens. Signing in starts a family; every refresh rotates the
token: the presented one is marked rotated and its successor is issued. Refresh tokens rotate on
every use; a token reused after the 30-second grace window revokes its whole family, because only
a stolen copy would come back that late. Within the window the same successor is returned again,
so parallel refreshes from several tabs all succeed.

Before anyone is signed in there is no user to act for, so these flows run in a `system`
context and record the signing-in user as the actor in the audit log. Failed attempts are
committed (audit rows, revocations) before the error is raised.

Every token pair carries each token's lifetime in seconds next to its expiry instant. The web
app times its session with the lifetimes on its own clock, because the API's clock may be frozen
at an anchor date far from the real one.
"""

import asyncio
import ipaddress
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.clock import Clock
from verve.core.config import Settings
from verve.core.context import Client as Client  # noqa: PLC0414 - still importable from here
from verve.core.db import session_clock, transaction
from verve.core.errors import NotFound, ProblemFieldError, Unauthorized, ValidationFailed
from verve.core.ids import IdFactory
from verve.core.permissions import permissions_for
from verve.core.ratelimit import LoginLimiter
from verve.core.rls import system_role
from verve.core.security import (
    ACCESS_REJECTED,
    PasswordHasher,
    Principal,
    Role,
    encode_access_token,
    hash_refresh_token,
    new_refresh_token,
    successor_refresh_token,
)
from verve.modules.audit import service as audit
from verve.modules.identity.models import RefreshToken, RevokedReason, TokenRevokedReason, User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Me, PasswordChange, Persona, PersonaCard, TokenPair
from verve.modules.org.cards import full_name, load_card
from verve.modules.org.models import Department, Employee

MAX_USER_AGENT_LENGTH: Final = 500
BEARER: Final = {"WWW-Authenticate": "Bearer"}
PERSONAS_DISABLED: Final = "Demo personas are not available here."


class InvalidCredentials(Unauthorized):
    """The email or password is wrong, or the user may not sign in (401). Never says which."""

    slug = "invalid-credentials"
    title = "Invalid credentials"


class InvalidRefreshToken(Unauthorized):
    """The refresh token is unknown, expired, revoked or reused (401). Sign in again."""

    slug = "invalid-refresh-token"
    title = "Invalid refresh token"


@dataclass(frozen=True, slots=True)
class Auth:
    """What the sign-in flows need from the app.

    Attributes:
        sessions: The session factory.
        clock: The application clock.
        ids: The id factory.
        secret: The key that signs access tokens and derives refresh-token successors.
        hasher: The password hasher.
        limiter: The sign-in rate limiter.
        settings: The API settings (token lifetimes, persona sign-in).
    """

    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    ids: IdFactory
    secret: str
    hasher: PasswordHasher
    limiter: LoginLimiter
    settings: Settings


async def login(auth: Auth, email: str, password: str, client: Client) -> TokenPair:
    """Sign in with email and password.

    Args:
        auth: The sign-in dependencies.
        email: The email the user typed.
        password: The password the user typed.
        client: Where the request comes from.

    Returns:
        The new session's tokens.

    Raises:
        RateLimited: If the client IP or the account is over its limit.
        InvalidCredentials: If the email is unknown, the password wrong or the user inactive.
    """
    await auth.limiter.check_ip(client.ip)
    await auth.limiter.check_account(email)
    async with transaction(auth.sessions, client.context("login")) as session:
        user = await _user_by_email(session, email)
        stored_hash = user.password_hash if user is not None else None
        # Unknown users are checked against a dummy hash, so both cases take as long.
        matches, new_hash = await asyncio.to_thread(
            auth.hasher.verify_password, password, stored_hash
        )
        tokens = None
        if user is not None and matches and user.is_active:
            if new_hash is not None and stored_hash is not None:
                await _store_rehash(session, user.id, stored_hash, new_hash)
            tokens = await _start_session(session, auth, user, client)
            await audit.record(
                session,
                action="auth.login",
                entity_type="user",
                entity_id=user.id,
                after={"method": "password"},
                actor_user_id=user.id,
            )
        elif user is not None:
            await audit.record(
                session,
                action="auth.login_failed",
                entity_type="user",
                entity_id=user.id,
                actor_user_id=user.id,
            )
    if tokens is None:
        await auth.limiter.record_failure(email)
        raise InvalidCredentials(
            "The email or password is incorrect, or the account is not active.", headers=BEARER
        )
    await auth.limiter.record_success(email)
    return tokens


async def persona_login(auth: Auth, persona: Persona, client: Client) -> TokenPair:
    """Sign in as a demo persona, without a password.

    Args:
        auth: The sign-in dependencies.
        persona: The persona to sign in as.
        client: Where the request comes from.

    Returns:
        The new session's tokens.

    Raises:
        NotFound: If persona sign-in is off in this profile, or the persona was never seeded
            or was deactivated.
        RateLimited: If the client IP made too many persona sign-ins.
    """
    if not auth.settings.persona_login_enabled:
        raise NotFound(PERSONAS_DISABLED)
    await auth.limiter.check_persona_ip(client.ip)
    async with transaction(auth.sessions, client.context("persona_login")) as session:
        user = await _user_by_email(session, PERSONA_EMAILS[persona])
        if user is None or not user.is_active:
            raise NotFound("This persona is not available: seed the database, or reactivate them.")
        tokens = await _start_session(session, auth, user, client)
        await audit.record(
            session,
            action="auth.login",
            entity_type="user",
            entity_id=user.id,
            after={"method": "persona", "persona": persona.value},
            actor_user_id=user.id,
        )
    return tokens


async def list_personas(auth: Auth, client: Client) -> list[PersonaCard]:
    """Return the cards of the role picker: the seeded personas, in a fixed order.

    Raises:
        NotFound: If persona sign-in is off in this profile.
    """
    if not auth.settings.persona_login_enabled:
        raise NotFound(PERSONAS_DISABLED)
    async with transaction(auth.sessions, client.context("list_personas")) as session:
        rows = (
            await session.execute(
                select(
                    User.email,
                    User.role,
                    Employee.first_name,
                    Employee.last_name,
                    Employee.title,
                    Employee.tile_color,
                    Department.name.label("department"),
                )
                .join(Employee, Employee.id == User.employee_id)
                .join(Department, Department.id == Employee.department_id)
                .where(User.email.in_(list(PERSONA_EMAILS.values())), User.is_active)
            )
        ).all()
    by_email = {row.email.lower(): row for row in rows}
    cards = []
    for persona, email in PERSONA_EMAILS.items():
        row = by_email.get(email)
        if row is not None:
            cards.append(
                PersonaCard(
                    persona=persona,
                    name=full_name(row.first_name, row.last_name),
                    title=row.title,
                    role=row.role,
                    department=row.department,
                    tile_color=row.tile_color,
                )
            )
    return cards


async def refresh(auth: Auth, token: str, client: Client) -> TokenPair:
    """Exchange a refresh token for new tokens.

    Args:
        auth: The sign-in dependencies.
        token: The refresh token.
        client: Where the request comes from.

    Returns:
        New tokens: a fresh successor, or, within the grace window after a rotation, the same
        successor the first refresh got.

    Raises:
        InvalidRefreshToken: If the token is unknown, expired or revoked, its session was
            ended, its user is inactive, or it was reused after the grace window (which also
            revokes its whole family; that revocation is committed before the error is raised).
    """
    async with transaction(auth.sessions, client.context("refresh")) as session:
        tokens = await _rotate(session, auth, token, client)
    if tokens is None:
        raise InvalidRefreshToken("Sign in again.", headers=BEARER)
    return tokens


async def logout(auth: Auth, token: str, client: Client) -> None:
    """End the session a refresh token belongs to; an unknown token is ignored.

    Args:
        auth: The sign-in dependencies.
        token: A refresh token of the session.
        client: Where the request comes from.
    """
    async with transaction(auth.sessions, client.context("logout")) as session:
        row = await session.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token))
        )
        if row is None:
            return
        revoked = await revoke_tokens(session, RevokedReason.LOGOUT, family_id=row.family_id)
        if revoked:
            await audit.record(
                session,
                action="auth.logout",
                entity_type="user",
                entity_id=row.user_id,
                actor_user_id=row.user_id,
            )


async def me(session: AsyncSession, principal: Principal) -> Me:
    """Return the signed-in user.

    Raises:
        Unauthorized: If the user no longer exists or was deactivated.
    """
    user = await session.get(User, principal.user_id)
    if user is None or not user.is_active:
        raise Unauthorized(ACCESS_REJECTED, headers=BEARER)
    return await describe_user(session, user, principal.role)


async def change_password(
    session: AsyncSession,
    principal: Principal,
    change: PasswordChange,
    *,
    hasher: PasswordHasher,
    limiter: LoginLimiter,
) -> None:
    """Set the signed-in user's password and end their other sessions and access tokens.

    The current password is required when the user has one; users without a password (such as
    the seeded ones) set their first password without it.

    Args:
        session: The signed-in user's session.
        principal: The signed-in user.
        change: The current and the new password.
        hasher: The password hasher.
        limiter: Wrong current passwords count toward the account's lockout.

    Raises:
        Unauthorized: If the user no longer exists or was deactivated.
        RateLimited: If the account is locked after too many wrong passwords.
        ValidationFailed: If the current password is missing or wrong.
    """
    user = await session.get(User, principal.user_id)
    if user is None or not user.is_active:
        raise Unauthorized(ACCESS_REJECTED, headers=BEARER)
    if user.password_hash is not None:
        await _check_current_password(user, change.current_password, hasher, limiter)
    new_hash = await asyncio.to_thread(hasher.hash_password, change.new_password)
    # Users may not update their own row directly (it holds their role); the current password
    # has been checked, so the system writes the new hash.
    async with system_role(session):
        user.password_hash = new_hash
        await revoke_tokens(
            session,
            RevokedReason.PASSWORD_CHANGE,
            user_id=user.id,
            keep_family=principal.session_id,
        )
    # A new password ends the person's access tokens too: a token taken with the old password
    # must not outlive it.
    await _revoke_access_tokens(session, user.id)
    await audit.record(
        session, action="user.password_changed", entity_type="user", entity_id=user.id
    )


async def _revoke_access_tokens(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Revoke a person's personal access tokens after a password change, as the system."""
    # Tokens are described by the assistant's tool scopes, and the tools read people through
    # modules that import this one, so the import waits until a revocation needs it.
    from verve.modules.identity.access_tokens import revoke_access_tokens  # noqa: PLC0415

    return await revoke_access_tokens(session, user_id, TokenRevokedReason.PASSWORD_CHANGE)


async def describe_user(session: AsyncSession, user: User, role: Role) -> Me:
    """Return `Me` for `user`, with the permissions of `role` (the role their token carries)."""
    card = await load_card(session, user.employee_id) if user.employee_id is not None else None
    return Me(
        user_id=user.id,
        email=user.email,
        role=role,
        employee=card,
        permissions=sorted(permissions_for(role)),
    )


async def revoke_tokens(
    session: AsyncSession,
    reason: RevokedReason,
    *,
    user_id: uuid.UUID | None = None,
    family_id: uuid.UUID | None = None,
    keep_family: uuid.UUID | None = None,
) -> int:
    """Revoke the live refresh tokens of a user or of a family. Needs the `system` role.

    Args:
        session: A session whose transaction runs as `system`; its clock dates the revocation.
        reason: Why the tokens are revoked.
        user_id: Revoke this user's tokens.
        family_id: Revoke this family's tokens.
        keep_family: Spare this family (the session making the change).

    Returns:
        How many tokens were revoked.
    """
    query = update(RefreshToken).where(RefreshToken.revoked_at.is_(None))
    if user_id is not None:
        query = query.where(RefreshToken.user_id == user_id)
    if family_id is not None:
        query = query.where(RefreshToken.family_id == family_id)
    if keep_family is not None:
        query = query.where(RefreshToken.family_id != keep_family)
    result = await session.execute(
        query.values(revoked_at=session_clock(session).now(), revoked_reason=reason),
        execution_options={"synchronize_session": False},
    )
    # An UPDATE returns a cursor result, which counts the rows it changed.
    return cast("CursorResult[*tuple[Any, ...]]", result).rowcount


async def _user_by_email(session: AsyncSession, email: str) -> User | None:
    # The column is case-insensitive (citext), so any capitalization finds the user.
    return await session.scalar(select(User).where(User.email == email.strip()))


async def _store_rehash(
    session: AsyncSession, user_id: uuid.UUID, old_hash: str, new_hash: str
) -> None:
    """Replace the hash a sign-in just verified with one at today's cost settings.

    A plain UPDATE that matches only the hash it replaces: if a parallel sign-in rehashed first,
    or the password changed in between, the row is left alone. Upgrading a hash is not an edit,
    so the row's version stays as it was.
    """
    await session.execute(
        update(User)
        .where(User.id == user_id, User.password_hash == old_hash)
        .values(password_hash=new_hash),
        execution_options={"synchronize_session": False},
    )


async def _start_session(
    session: AsyncSession, auth: Auth, user: User, client: Client
) -> TokenPair:
    """Start a token family for `user` and return its first tokens."""
    # A plain UPDATE rather than a change to the loaded row: signing in is not an edit, so the
    # row's version stays (an admin's If-Match on this user remains valid), and two sign-ins as
    # the same person at the same moment don't collide on that version.
    await session.execute(
        update(User).where(User.id == user.id).values(last_login_at=auth.clock.now()),
        execution_options={"synchronize_session": False},
    )
    token = new_refresh_token()
    row = _token_row(auth, user.id, token, client)
    session.add(row)
    return await _token_pair(session, auth, user, row, token, now=row.issued_at)


async def _rotate(
    session: AsyncSession, auth: Auth, token: str, client: Client
) -> TokenPair | None:
    """Rotate `token` (see `refresh`); returns `None` when the refresh must fail."""
    now = auth.clock.now()
    # The row lock makes parallel refreshes of one token take turns: the first rotates, the
    # rest find it rotated within the grace window and get the same successor.
    row = await session.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(token))
        .with_for_update()
    )
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    # Checked before either path below, so a first rotation and a repeat within the grace window
    # both refuse a session that was ended.
    if await _complete_family_revocation(session, row.family_id):
        return None
    successor = successor_refresh_token(token, secret=auth.secret)
    if row.rotated_at is not None:
        if now - row.rotated_at > auth.settings.refresh_grace:
            await _revoke_reused_family(session, row)
            return None
        return await _repeat_rotation(session, auth, row, successor, now)
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    row.rotated_at = now
    next_row = _token_row(auth, user.id, successor, client, parent=row)
    session.add(next_row)
    return await _token_pair(session, auth, user, next_row, successor, now=next_row.issued_at)


async def _repeat_rotation(
    session: AsyncSession, auth: Auth, row: RefreshToken, successor: str, now: datetime
) -> TokenPair | None:
    """Return the successor a rotation already issued at `now`, if it is still valid."""
    next_row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(successor))
    )
    user = await session.get(User, row.user_id)
    if next_row is None or next_row.revoked_at is not None or user is None or not user.is_active:
        return None
    return await _token_pair(session, auth, user, next_row, successor, now=now)


async def _complete_family_revocation(session: AsyncSession, family_id: uuid.UUID) -> bool:
    """Revoke the rest of a token family that was revoked, and say whether it was.

    Revocations always end whole families (or all of a user's), so one revoked token means the
    session was ended. A rotation running at the same moment can still leave its new successor
    live: the revoking UPDATE took its snapshot before that successor existed. Such a straggler
    is revoked here, with the reason the family was revoked for.

    Args:
        session: A session whose transaction runs as `system`.
        family_id: The family of the token being refreshed.

    Returns:
        Whether the family had been revoked, so the refresh must fail.
    """
    reason = await session.scalar(
        select(RefreshToken.revoked_reason)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_not(None))
        .order_by(RefreshToken.revoked_at)
        .limit(1)
    )
    if reason is None:
        return False
    await revoke_tokens(session, reason, family_id=family_id)
    return True


async def _revoke_reused_family(session: AsyncSession, row: RefreshToken) -> None:
    await revoke_tokens(session, RevokedReason.REUSE, family_id=row.family_id)
    await audit.record(
        session,
        action="auth.refresh_reused",
        entity_type="user",
        entity_id=row.user_id,
        after={"family_id": row.family_id},
    )


def _token_row(
    auth: Auth,
    user_id: uuid.UUID,
    token: str,
    client: Client,
    parent: RefreshToken | None = None,
) -> RefreshToken:
    """Return the row of a new refresh token: a new family's first, or `parent`'s successor."""
    issued_at = auth.clock.now()
    user_agent = client.user_agent[:MAX_USER_AGENT_LENGTH] if client.user_agent else None
    return RefreshToken(
        id=auth.ids.new(),
        user_id=user_id,
        family_id=auth.ids.new() if parent is None else parent.family_id,
        parent_id=None if parent is None else parent.id,
        token_hash=hash_refresh_token(token),
        issued_at=issued_at,
        expires_at=issued_at + auth.settings.refresh_token_ttl,
        user_agent=user_agent,
        ip=_ip_or_none(client.ip),
    )


async def _token_pair(  # noqa: PLR0913 - the session's parts, then the moment, by keyword
    session: AsyncSession, auth: Auth, user: User, row: RefreshToken, token: str, *, now: datetime
) -> TokenPair:
    """Return a new access token and `row`'s refresh token, handed out at `now`.

    The access token is new, so its lifetime is its whole validity (its `exp` minus its `iat`).
    The refresh token's is what is left of it at `now`: less than its whole validity when a
    repeated rotation hands out a successor issued a few seconds earlier.
    """
    principal = Principal(
        user_id=user.id, employee_id=user.employee_id, role=user.role, session_id=row.family_id
    )
    access_ttl = auth.settings.access_token_ttl
    access_token, access_expires_at = encode_access_token(
        principal, clock=auth.clock, ids=auth.ids, secret=auth.secret, ttl=access_ttl
    )
    return TokenPair(
        access_token=access_token,
        access_expires_at=access_expires_at,
        access_expires_in=whole_seconds(access_ttl),
        refresh_token=token,
        refresh_expires_at=row.expires_at,
        refresh_expires_in=whole_seconds(row.expires_at - now),
        user=await describe_user(session, user, user.role),
    )


def whole_seconds(span: timedelta) -> int:
    """Return `span` in whole seconds, rounded down so it never reads longer, and at least zero."""
    return max(0, span // timedelta(seconds=1))


async def _check_current_password(
    user: User, current_password: str | None, hasher: PasswordHasher, limiter: LoginLimiter
) -> None:
    field = "/body/current_password"
    if current_password is None:
        raise ValidationFailed(
            "Enter your current password.",
            errors=[ProblemFieldError(pointer=field, detail="Field required")],
        )
    await limiter.check_account(user.email)
    matches, _ = await asyncio.to_thread(
        hasher.verify_password, current_password, user.password_hash
    )
    if not matches:
        await limiter.record_failure(user.email)
        raise ValidationFailed(
            "The current password is incorrect.",
            errors=[ProblemFieldError(pointer=field, detail="Incorrect password")],
        )


def _ip_or_none(ip: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    # The peer "address" of some test and proxy setups is a name, which an inet column refuses.
    if ip is None:
        return None
    try:
        return ipaddress.ip_address(ip)
    except ValueError:
        return None
