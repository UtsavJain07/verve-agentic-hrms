"""The table of the files module (migration 0014)."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, TextEnum
from verve.core.storage import FileKind


class StoredFileRow(Base):
    """One stored file. Identical bytes are stored once, and a stored file never changes.

    Attributes:
        id: The file's id.
        sha256: The SHA-256 digest of its bytes; no two files share one.
        content_type: What the content is, told from the bytes.
        size_bytes: How many bytes it has.
        data: The bytes; loaded only when asked for, since a file may be large.
        filename: The name it was first uploaded with.
        uploaded_by: The user who first uploaded it; `None` when it came from the careers form.
        created_at: When it was first stored.
    """

    __tablename__ = "files"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    sha256: Mapped[bytes] = mapped_column(BYTEA, unique=True)
    content_type: Mapped[FileKind] = mapped_column(TextEnum(FileKind))
    size_bytes: Mapped[int]
    data: Mapped[bytes] = mapped_column(BYTEA, deferred=True)
    filename: Mapped[str]
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    created_at: Mapped[datetime]
