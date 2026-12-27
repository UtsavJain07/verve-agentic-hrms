"""The audit log table (migration 0004, with the access token's id from 0037)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, FetchedValue
from sqlalchemy.dialects.postgresql import BYTEA, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.context import Channel
from verve.core.models import Base, TextEnum


class AuditLog(Base):
    """One audited event. The chain columns are filled by the database when the row commits.

    Attributes:
        seq: Insertion order, numbered by the database.
        chain_seq: Position in the hash chain, set at commit.
        at: When the event happened, from the application clock.
        actor_user_id: The user who acted, or `None` for the system.
        channel: Where the change came from.
        action: What happened, such as `employee.transferred`.
        entity_type: The kind of thing it happened to, such as `employee`.
        entity_id: The id of that thing.
        before: The changed fields before (redacted).
        after: The changed fields after (redacted).
        request_id: The HTTP request that caused it.
        run_id: The agent run that caused it.
        token_id: The personal access token an MCP client used; only on the `mcp` channel.
        prev_hash: The previous row's hash, set at commit.
        hash: SHA-256 of `prev_hash` and this row's canonical form, set at commit.
    """

    __tablename__ = "audit_log"
    # Inserting with RETURNING would need SELECT on the new row, which most roles lack.
    __table_args__ = {"schema": "audit", "implicit_returning": False}  # noqa: RUF012

    # The database numbers each row (an identity column, GENERATED ALWAYS). Declared as a plain
    # server-side value: as an autoincrement column without RETURNING, SQLAlchemy would fetch the
    # next number itself and send it, which the column refuses.
    seq: Mapped[int] = mapped_column(
        BigInteger, FetchedValue(), primary_key=True, autoincrement=False
    )
    chain_seq: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    at: Mapped[datetime]
    actor_user_id: Mapped[uuid.UUID | None]
    channel: Mapped[Channel] = mapped_column(TextEnum(Channel))
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[uuid.UUID | None]
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    request_id: Mapped[str | None]
    run_id: Mapped[uuid.UUID | None]
    token_id: Mapped[uuid.UUID | None]
    prev_hash: Mapped[bytes | None] = mapped_column(BYTEA)
    hash: Mapped[bytes | None] = mapped_column(BYTEA)
