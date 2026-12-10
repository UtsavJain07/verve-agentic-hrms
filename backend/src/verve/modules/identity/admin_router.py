"""Routes of user administration, under `/admin/users` (permission `admin.users`)."""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Response

from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal, Role
from verve.modules.identity import users
from verve.modules.identity.schemas import AdminUser, AdminUserUpdate

router = APIRouter(prefix="/admin/users", tags=["admin"])

UserAdmin = Annotated[Principal, require(Permission.ADMIN_USERS)]


@router.get("", name="list_admin_users")
async def list_admin_users(
    _admin: UserAdmin,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100, description="Part of an email or name.")] = None,
    role: Annotated[Role | None, Query(description="Only users with this role.")] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[AdminUser]:
    """List users by email, with their employee cards."""
    items, next_cursor = await users.list_users(session, q=q, role=role, cursor=cursor, limit=limit)
    return Page[AdminUser](items=items, next_cursor=next_cursor)


@router.patch("/{user_id}", name="update_admin_user")
async def update_admin_user(
    user_id: uuid.UUID,
    body: AdminUserUpdate,
    admin: UserAdmin,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> AdminUser:
    """Change a user's role or deactivate them (which ends their sessions); needs `If-Match`.

    Admins cannot demote or deactivate themselves (409), and the last active admin stays one
    (409 `last-admin`). An admin who has been demoted or deactivated since their token was
    issued gets 403.
    """
    user = await users.update_user(session, admin, user_id, body, if_match)
    set_etag(response, user.version)
    return user


@router.post(
    "/{user_id}/revoke-sessions", name="revoke_user_sessions", status_code=HTTPStatus.NO_CONTENT
)
async def revoke_user_sessions(user_id: uuid.UUID, admin: UserAdmin, session: SessionDep) -> None:
    """End every session of a user; their current access tokens lapse within 15 minutes.

    An admin who has been demoted or deactivated since their token was issued gets 403.
    """
    await users.revoke_sessions(session, admin, user_id)
