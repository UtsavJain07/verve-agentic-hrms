"""Users: creating them, naming them, and the admin's user list, role changes and revocations.

Admins change roles and deactivate users; deactivating a user ends all their sessions at once.
There is always an active admin left to undo a mistake: nobody can demote or deactivate
themselves, and no change may take away the last active admin.

A role change reaches the user's access token at their next refresh (within 15 minutes), and
most routes accept that delay. Changing users does not: it reads the acting admin's own row
again, so an admin who was demoted or deactivated cannot spend the rest of their token on it.

HR's changes to people reach their users too: someone whose exit takes effect is deactivated,
and a new work email becomes the sign-in email. HR may not change users directly, so those
steps run with the `system` role once the HR change itself has been allowed.
"""

import asyncio
import uuid
from collections.abc import Iterable, Mapping
from typing import Final

from sqlalchemy import Text, cast, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import Conflict, Forbidden, NotFound
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.search import LIKE_ESCAPE, contains_pattern
from verve.core.security import PasswordHasher, Principal, Role
from verve.modules.audit import service as audit
from verve.modules.identity.models import RevokedReason, TokenRevokedReason, User
from verve.modules.identity.schemas import AdminUser, AdminUserUpdate
from verve.modules.identity.service import revoke_tokens
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Employee

USERS_LISTING: Final = "users:email"
NO_SUCH_USER: Final = "There is no such user."
NO_LONGER_ADMIN: Final = "You are no longer an active admin. Sign in again."
LAST_ADMIN: Final = (
    "This is the last active admin. Make another user an admin first, so someone can still "
    "manage users."
)


class LastAdmin(Conflict):
    """The change would leave no active admin to manage users (409)."""

    slug = "last-admin"
    title = "Last admin"


async def create_user(
    session: AsyncSession, *, email: str, role: Role, employee_id: uuid.UUID | None
) -> User:
    """Create a user without a password, and audit it.

    Args:
        session: A session whose role may create users (HR, admin or system).
        email: The sign-in email.
        role: The role.
        employee_id: The employee the user is, if any.

    Returns:
        The new user, already flushed (a duplicate email fails here).
    """
    user = User(
        email=email,
        password_hash=None,
        role=role,
        is_active=True,
        employee_id=employee_id,
        last_login_at=None,
    )
    session.add(user)
    await session.flush()
    await audit.record(
        session,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        after={"email": email, "role": role, "employee_id": employee_id},
    )
    return user


async def display_names(session: AsyncSession, user_ids: set[uuid.UUID]) -> Mapping[uuid.UUID, str]:
    """Return each user's name: their employee name, or their email without an employee record.

    Users the session may not see are left out.
    """
    if not user_ids:
        return {}
    rows = (
        await session.execute(
            select(User.id, User.email, Employee.first_name, Employee.last_name)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(User.id.in_(user_ids))
        )
    ).all()
    return {
        row.id: full_name(row.first_name, row.last_name) if row.first_name else row.email
        for row in rows
    }


async def list_users(
    session: AsyncSession, *, q: str | None, role: Role | None, cursor: str | None, limit: int
) -> tuple[list[AdminUser], str | None]:
    """Return one page of users, by email.

    Args:
        session: An admin's session.
        q: Part of the email or the employee name, if filtering.
        role: Only this role, if filtering.
        cursor: The `next_cursor` of the previous page, if any.
        limit: The page size.

    Returns:
        The users and the next page's cursor.
    """
    email_key = func.lower(cast(User.email, Text))
    # The cursor keeps the key as the database computed it, so pages meet exactly whatever the
    # database's collation and case rules are.
    query = select(User, email_key.label("sort_key")).outerjoin(
        Employee, Employee.id == User.employee_id
    )
    if role is not None:
        query = query.where(User.role == role)
    if q:
        pattern = contains_pattern(q)
        name = func.lower(Employee.first_name + " " + Employee.last_name)
        query = query.where(
            or_(email_key.like(pattern, escape=LIKE_ESCAPE), name.like(pattern, escape=LIKE_ESCAPE))
        )
    if cursor is not None:
        after_email, after_id = decode_cursor(cursor, USERS_LISTING, [key_text, key_uuid])
        query = query.where(tuple_(email_key, User.id) > tuple_(after_email, after_id))
    rows = (await session.execute(query.order_by(email_key, User.id).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, USERS_LISTING, lambda row: [row.sort_key, row.User.id])
    return await admin_users(session, [row.User for row in page]), next_cursor


async def update_user(
    session: AsyncSession,
    admin: Principal,
    user_id: uuid.UUID,
    change: AdminUserUpdate,
    expected_versions: frozenset[int],
) -> AdminUser:
    """Change a user's role or whether they may sign in.

    Args:
        session: An admin's session.
        admin: The admin making the change.
        user_id: The user to change.
        change: The new role and/or active flag.
        expected_versions: The versions named by `If-Match`.

    Returns:
        The user after the change.

    Raises:
        Forbidden: If the admin is no longer an active admin.
        NotFound: If there is no such user.
        PreconditionFailed: If the user changed since the admin read it.
        LastAdmin: If the change would leave no active admin.
        Conflict: If admins try to demote or deactivate themselves.
    """
    active_admins = await check_acting_admin(session, admin)
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound(NO_SUCH_USER)
    check_version(expected_versions, user.version)
    role = user.role if change.role is None else change.role
    is_active = user.is_active if change.is_active is None else change.is_active
    refuse_losing_the_last_admin(active_admins, user, stays_admin=role is Role.ADMIN and is_active)
    if user.id == admin.user_id and (role != user.role or not is_active):
        raise Conflict("You cannot change your own role or deactivate yourself.")
    before = {"role": user.role, "is_active": user.is_active}
    user.role, user.is_active = role, is_active
    old, new = audit.changed_fields(before, {"role": role, "is_active": is_active})
    if new:
        await session.flush()
        if before["is_active"] and not user.is_active:
            async with system_role(session):
                await revoke_tokens(session, RevokedReason.DEACTIVATED, user_id=user.id)
                await _revoke_access_tokens(session, user.id, TokenRevokedReason.DEACTIVATED)
        await audit.record(
            session,
            action="user.updated",
            entity_type="user",
            entity_id=user.id,
            before=old,
            after=new,
        )
    return (await admin_users(session, [user]))[0]


async def revoke_sessions(session: AsyncSession, admin: Principal, user_id: uuid.UUID) -> None:
    """End every session of a user; their access tokens lapse within 15 minutes.

    Args:
        session: An admin's session.
        admin: The admin ending the sessions.
        user_id: Whose sessions end.

    Raises:
        Forbidden: If the admin is no longer an active admin.
        NotFound: If there is no such user.
    """
    await check_acting_admin(session, admin)
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound(NO_SUCH_USER)
    async with system_role(session):
        revoked = await revoke_tokens(session, RevokedReason.ADMIN, user_id=user.id)
        await _revoke_access_tokens(session, user.id, TokenRevokedReason.ADMIN)
    await audit.record(
        session,
        action="user.sessions_revoked",
        entity_type="user",
        entity_id=user.id,
        after={"revoked_tokens": revoked},
    )


async def check_acting_admin(session: AsyncSession, admin: Principal) -> frozenset[uuid.UUID]:
    """Refuse an admin whose access token outlived their admin role, before they change users.

    Access tokens are checked without the database, so a token can still say `admin` for up to
    15 minutes after its user was demoted or deactivated. Reading the admins' rows again here,
    in the transaction that makes the change, closes that gap for changes to users.

    Args:
        session: The admin's session.
        admin: The admin, as their access token describes them.

    Returns:
        The ids of the active admins, whose rows stay locked (see `lock_active_admins`).

    Raises:
        Forbidden: If the admin is no longer an active admin.
    """
    active_admins = await lock_active_admins(session)
    if admin.user_id not in active_admins:
        raise Forbidden(NO_LONGER_ADMIN)
    return active_admins


async def lock_active_admins(session: AsyncSession) -> frozenset[uuid.UUID]:
    """Lock the active admins' rows until the transaction ends, and return their ids.

    Every change that could take away an admin takes these locks first, so such changes run one
    after another and each sees the result of the one before: two admins demoting each other at
    the same moment cannot both succeed. Locking in id order means two changes never deadlock.

    Args:
        session: A session whose role may update users (an admin, or the `system` role).

    Returns:
        The ids of the active admins.
    """
    admins = await session.scalars(
        select(User.id)
        .where(User.role == Role.ADMIN, User.is_active)
        .order_by(User.id)
        .with_for_update()
    )
    return frozenset(admins)


def refuse_losing_the_last_admin(
    active_admins: frozenset[uuid.UUID], user: User, *, stays_admin: bool
) -> None:
    """Refuse a change that takes away the only active admin.

    Args:
        active_admins: The ids `lock_active_admins` returned.
        user: The user being changed.
        stays_admin: Whether the user is still an active admin after the change.

    Raises:
        LastAdmin: If the user is the only active admin and stays_admin is false.
    """
    if not stays_admin and active_admins == {user.id}:
        raise LastAdmin(LAST_ADMIN)


async def deactivate_leaver(session: AsyncSession, employee_id: uuid.UUID) -> None:
    """Deactivate the user of someone whose exit has taken effect, and end their sessions.

    The caller has already checked that the exit is allowed. People without a user, or whose
    user is already inactive, are left as they are.

    Args:
        session: The session recording the exit.
        employee_id: The person who has left.

    Raises:
        LastAdmin: If their user is the last active admin.
    """
    async with system_role(session):
        # The admins are locked before the user's row, in the same order as every other change
        # that can take away an admin, so the two never deadlock.
        active_admins = await lock_active_admins(session)
        user = await _lock_user_of(session, employee_id)
        if user is None or not user.is_active:
            return
        refuse_losing_the_last_admin(active_admins, user, stays_admin=False)
        user.is_active = False
        await revoke_tokens(session, RevokedReason.DEACTIVATED, user_id=user.id)
        await _revoke_access_tokens(session, user.id, TokenRevokedReason.DEACTIVATED)
    await audit.record(
        session,
        action="user.updated",
        entity_type="user",
        entity_id=user.id,
        before={"is_active": True},
        after={"is_active": False},
    )


async def change_sign_in_email(session: AsyncSession, employee_id: uuid.UUID, email: str) -> None:
    """Give a person's user their new work email, so the two never drift apart.

    If another user already signs in with `email`, the write fails as a duplicate, which the API
    reports as a conflict (409), as it does for a duplicate work email.

    Args:
        session: The session that changed the work email; the caller has checked that change.
        employee_id: The person. A person without a user is left as they are.
        email: Their new work email.
    """
    async with system_role(session):
        user = await _lock_user_of(session, employee_id)
        if user is None or user.email == email:
            return
        before = {"email": user.email}
        user.email = email
    await audit.record(
        session,
        action="user.updated",
        entity_type="user",
        entity_id=user.id,
        before=before,
        after={"email": email},
    )


async def _lock_user_of(session: AsyncSession, employee_id: uuid.UUID) -> User | None:
    """Return a person's user, locked so a sign-in at the same moment cannot change it meanwhile.

    Needs the `system` role: other roles may not lock users.
    """
    user: User | None = await session.scalar(
        select(User).where(User.employee_id == employee_id).with_for_update()
    )
    return user


async def set_password(
    session: AsyncSession, email: str, password: str, hasher: PasswordHasher
) -> bool:
    """Set a user's password from the command line and end all their sessions.

    Args:
        session: A session in a `system` context.
        email: The user's sign-in email.
        password: The new password.
        hasher: The password hasher.

    Returns:
        Whether the user exists.
    """
    user = await session.scalar(select(User).where(User.email == email.strip()))
    if user is None:
        return False
    user.password_hash = await asyncio.to_thread(hasher.hash_password, password)
    await revoke_tokens(session, RevokedReason.PASSWORD_CHANGE, user_id=user.id)
    await _revoke_access_tokens(session, user.id, TokenRevokedReason.PASSWORD_CHANGE)
    await audit.record(session, action="user.password_set", entity_type="user", entity_id=user.id)
    return True


async def admin_users(session: AsyncSession, users: Iterable[User]) -> list[AdminUser]:
    """Build the admin list's rows for `users`, with their employee cards."""
    listed = list(users)
    cards = await load_cards(
        session, [user.employee_id for user in listed if user.employee_id is not None]
    )
    return [
        AdminUser(
            id=user.id,
            email=user.email,
            role=user.role,
            is_active=user.is_active,
            employee=cards.get(user.employee_id) if user.employee_id is not None else None,
            last_login_at=user.last_login_at,
            version=user.version,
        )
        for user in listed
    ]


async def _revoke_access_tokens(
    session: AsyncSession, user_id: uuid.UUID, reason: TokenRevokedReason
) -> int:
    """Revoke a person's personal access tokens with their sessions, as the system."""
    # Tokens are described by the assistant's tool scopes, and the tools read people through
    # modules that import this one, so the import waits until a revocation needs it.
    from verve.modules.identity.access_tokens import revoke_access_tokens  # noqa: PLC0415

    return await revoke_access_tokens(session, user_id, reason)
