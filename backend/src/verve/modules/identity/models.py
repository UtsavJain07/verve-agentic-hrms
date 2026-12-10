"""Tables of the identity module: users and their refresh tokens (migration 0002)."""

import uuid
from datetime import datetime
from enum import StrEnum
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import ForeignKey
from sqlalchemy.dialects.postgresql import BYTEA, CITEXT, INET
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum
from verve.core.security import Role


class RevokedReason(StrEnum):
    """Why a refresh token stopped working."""

    LOGOUT = "logout"
    REUSE = "reuse"
    ADMIN = "admin"
    DEACTIVATED = "deactivated"
    PASSWORD_CHANGE = "password_change"  # noqa: S105 - a reason, not a secret


class User(Entity, Base):
    """Someone who can sign in.

    Attributes:
        email: The sign-in email, compared without regard to case.
        password_hash: Argon2id hash, or `None` when the user has no password yet.
        role: What the user may do.
        is_active: Whether the user may sign in at all.
        employee_id: The employee record this user is, if any.
        last_login_at: When the user last signed in.
    """

    __tablename__ = "users"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str | None]
    role: Mapped[Role] = mapped_column(TextEnum(Role))
    is_active: Mapped[bool]
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app.employees.id"), unique=True
    )
    last_login_at: Mapped[datetime | None]


class RefreshToken(Base):
    """One refresh token. Only its hash is stored; rotations form a family.

    Attributes:
        id: The token's id.
        user_id: The user it signs in.
        family_id: Every token rotated from the same sign-in shares this id.
        parent_id: The token this one replaced, if any.
        token_hash: SHA-256 of the token.
        issued_at: When it was issued.
        expires_at: When it stops working.
        rotated_at: When it was exchanged for its successor.
        revoked_at: When it was revoked.
        revoked_reason: Why it was revoked.
        user_agent: The client that received it.
        ip: The client's IP address.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(unique=True)
    token_hash: Mapped[bytes] = mapped_column(BYTEA, unique=True)
    issued_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    rotated_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[RevokedReason | None] = mapped_column(TextEnum(RevokedReason))
    user_agent: Mapped[str | None]
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
