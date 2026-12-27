"""Tables of the identity module: users, their refresh tokens and their personal access tokens.

Users and refresh tokens come from migration 0002, personal access tokens from migration 0036.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import ForeignKey, Text
from sqlalchemy.dialects.postgresql import ARRAY, BYTEA, CITEXT, INET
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


class TokenRevokedReason(StrEnum):
    """Why a personal access token stopped working before or at its expiry."""

    USER = "user"
    ADMIN = "admin"
    DEACTIVATED = "deactivated"
    PASSWORD_CHANGE = "password_change"  # noqa: S105 - a reason, not a secret
    EXPIRED = "expired"


class PersonalAccessToken(Entity, Base):
    """A personal access token an MCP client acts with. Only its hash is stored.

    Attributes:
        user_id: Whose token it is; the client acts as this person.
        name: What it is for, such as "VS Code"; unique among the person's live tokens.
        prefix: `vrv_pat_` and the token's next 8 characters, to recognise it by.
        token_hash: SHA-256 of the token.
        scopes: What it may do, sorted, without duplicates.
        expires_at: When it stops working.
        last_used_at: When a client last used it, written at most once a minute.
        revoked_at: When it was revoked.
        revoked_reason: Why it was revoked.
    """

    __tablename__ = "personal_access_tokens"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    name: Mapped[str]
    prefix: Mapped[str]
    token_hash: Mapped[bytes] = mapped_column(BYTEA, unique=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[TokenRevokedReason | None] = mapped_column(TextEnum(TokenRevokedReason))
