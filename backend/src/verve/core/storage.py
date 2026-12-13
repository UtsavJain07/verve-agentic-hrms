"""Uploaded files as the rest of the code sees them: their kinds, a checked upload, a stored file.

`Storage` is what keeps the bytes. Callers check the caller's access to the record that owns a
file before they read or save it; the store itself never decides who may see what. Postgres is
the only store today, and another one (an object store, say) would change no caller.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    # Only for the annotations: the process that reads a document's text imports `FileKind` from
    # here and never opens a database session, so it does not load SQLAlchemy.
    from sqlalchemy.ext.asyncio import AsyncSession


class FileKind(StrEnum):
    """What a file is, told from its content; the value is the MIME type stored and served."""

    PDF = "application/pdf"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    PNG = "image/png"
    JPEG = "image/jpeg"
    MARKDOWN = "text/markdown"
    TEXT = "text/plain"


@dataclass(frozen=True, slots=True)
class CheckedUpload:
    """An upload that passed its checks; never built from what the client claims.

    Attributes:
        kind: What the content is.
        data: The bytes.
        sha256: Their SHA-256 digest.
        filename: The cleaned name; its extension matches `kind`.
    """

    kind: FileKind
    data: bytes
    sha256: bytes
    filename: str


@dataclass(frozen=True, slots=True)
class StoredFile:
    """A file the store holds.

    Attributes:
        id: Its id.
        kind: What the content is.
        size_bytes: Its size.
        sha256: The SHA-256 digest of its bytes.
    """

    id: uuid.UUID
    kind: FileKind
    size_bytes: int
    sha256: bytes


class Storage(Protocol):
    """Keeps the bytes of uploaded files."""

    async def save(
        self, session: "AsyncSession", upload: CheckedUpload, *, uploaded_by: uuid.UUID | None
    ) -> StoredFile:
        """Store an upload, or find the file that already has the same bytes."""

    async def read(self, session: "AsyncSession", file_id: uuid.UUID) -> bytes:
        """Return a file's bytes."""

    async def prune_orphans(self, session: "AsyncSession", *, before: datetime) -> int:
        """Delete files created before `before` that no record points to; return how many."""
