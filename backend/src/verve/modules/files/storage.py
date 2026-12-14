"""The file store in Postgres: one row per distinct content, read and written as the system.

Every method runs as the system, because people never reach `app.files` directly: the caller
first checks, in the caller's own context, that they may see the record that owns the file (a
resume, say), and only then saves or reads the bytes here.

Identical bytes are stored once: saving inserts the file unless one with the same SHA-256 exists,
and a concurrent save of the same bytes waits on the unique index until the first one commits.
The nightly prune deletes the files no record points to, a day after they were stored, so an
upload whose record never came (a request that failed after the save) does not stay.
"""

import uuid
from datetime import datetime
from typing import Annotated, Final

from fastapi import Depends
from sqlalchemy import ColumnElement, column, delete, exists, select, table
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import rows_changed, session_clock, session_ids
from verve.core.errors import Conflict, NotFound
from verve.core.rls import system_role
from verve.core.storage import CheckedUpload, Storage, StoredFile
from verve.modules.files.models import StoredFileRow

# Every (table, column) that points to a stored file; a file none of them names is an orphan.
# Later versions add their tables here.
REFERENCES: Final[tuple[tuple[str, str], ...]] = (
    ("app.resumes", "file_id"),
    ("app.document_versions", "file_id"),
)
# Saving inserts or finds the file; a prune may delete the found one in between, once.
SAVE_ATTEMPTS: Final = 2
FILE_GONE: Final = "The file no longer exists."
SAVE_RACED: Final = "The same file was being deleted while it was saved. Upload it again."


class PostgresStorage:
    """Keeps uploaded files in `app.files`, identical bytes once."""

    async def save(
        self, session: AsyncSession, upload: CheckedUpload, *, uploaded_by: uuid.UUID | None
    ) -> StoredFile:
        """Store an upload, or find the file that already has the same bytes.

        Args:
            session: The caller's session; the file is part of its transaction.
            upload: The checked upload.
            uploaded_by: The user who uploaded it; `None` for the careers form.

        Returns:
            The stored file: a new one, or the one with the same bytes.
        """
        async with system_role(session):
            for _ in range(SAVE_ATTEMPTS):
                stored = await _insert(session, upload, uploaded_by)
                if stored is None:
                    stored = await _find(session, upload)
                if stored is not None:
                    return stored
        # Only a prune deleting the same bytes twice within one save gets here.
        raise Conflict(SAVE_RACED)

    async def read(self, session: AsyncSession, file_id: uuid.UUID) -> bytes:
        """Return a file's bytes.

        Raises:
            NotFound: If there is no such file.
        """
        async with system_role(session):
            data = await session.scalar(
                select(StoredFileRow.data).where(StoredFileRow.id == file_id)
            )
        if data is None:
            raise NotFound(FILE_GONE)
        return data

    async def prune_orphans(self, session: AsyncSession, *, before: datetime) -> int:
        """Delete files created before `before` that no record points to; return how many.

        Each file goes in its own savepoint: a record that takes an old file meanwhile (an
        upload of the same bytes) keeps it, since the foreign key refuses that one delete. The
        nightly job calls it in a system context, which each savepoint acts for.
        """
        deleted = 0
        async with system_role(session):
            orphans = await session.scalars(
                select(StoredFileRow.id)
                .where(StoredFileRow.created_at < before, *_unreferenced())
                .order_by(StoredFileRow.id)
            )
            for file_id in orphans.all():
                deleted += await _delete_orphan(session, file_id)
        return deleted


def get_storage() -> Storage:
    """FastAPI dependency returning the file store."""
    return PostgresStorage()


StorageDep = Annotated[Storage, Depends(get_storage)]


async def _insert(
    session: AsyncSession, upload: CheckedUpload, uploaded_by: uuid.UUID | None
) -> StoredFile | None:
    """Insert the file unless one with the same bytes exists; return it when it was new."""
    file_id = await session.scalar(
        pg_insert(StoredFileRow)
        .values(
            id=session_ids(session).new(),
            sha256=upload.sha256,
            content_type=upload.kind,
            size_bytes=len(upload.data),
            data=upload.data,
            filename=upload.filename,
            uploaded_by=uploaded_by,
            created_at=session_clock(session).now(),
        )
        .on_conflict_do_nothing(index_elements=["sha256"])
        .returning(StoredFileRow.id)
    )
    if file_id is None:
        return None
    return StoredFile(
        id=file_id, kind=upload.kind, size_bytes=len(upload.data), sha256=upload.sha256
    )


async def _find(session: AsyncSession, upload: CheckedUpload) -> StoredFile | None:
    """Return the stored file with the upload's bytes, if there is one."""
    row = (
        await session.execute(
            select(StoredFileRow.id, StoredFileRow.content_type, StoredFileRow.size_bytes).where(
                StoredFileRow.sha256 == upload.sha256
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return StoredFile(
        id=row.id, kind=row.content_type, size_bytes=row.size_bytes, sha256=upload.sha256
    )


async def _delete_orphan(session: AsyncSession, file_id: uuid.UUID) -> int:
    """Delete one orphan in a savepoint; return 0 if a record took it meanwhile."""
    try:
        async with session.begin_nested():
            result = await session.execute(
                delete(StoredFileRow).where(StoredFileRow.id == file_id, *_unreferenced()),
                execution_options={"synchronize_session": False},
            )
    except IntegrityError:
        return 0
    return rows_changed(result)


def _unreferenced() -> list[ColumnElement[bool]]:
    """Return the conditions "no row of `REFERENCES` points to the file"."""
    conditions: list[ColumnElement[bool]] = []
    for qualified, name in REFERENCES:
        schema, table_name = qualified.split(".")
        referrer = table(table_name, column(name), schema=schema)
        conditions.append(~exists().where(referrer.c[name] == StoredFileRow.id))
    return conditions
