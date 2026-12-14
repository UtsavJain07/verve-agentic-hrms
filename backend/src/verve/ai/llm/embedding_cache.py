"""The embedding cache: vectors of texts embedded before, so a text is sent once per model.

A vector is kept under its model's id (its pooling included, such as
`@cf/baai/bge-small-en-v1.5:cls`) and the SHA-256 of the exact text sent, a question's instruction
prefix included. The cache holds vectors of passages that not everyone may read, so the database
cache reads and writes in a `system` transaction of its own (migration 0020 lets no person's role
see a row), and it never fails an embedding: a cache that cannot be read misses, and one that cannot
be written is skipped, each with a log line.

Only vectors a live provider made belong here; fake and replayed ones are not cached, or they would
be read back under a live model's id.
"""

import hashlib
import struct
from collections.abc import Sequence
from datetime import datetime
from typing import Final, Protocol

import structlog
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.context import system_context
from verve.core.db import session_clock, transaction
from verve.core.models import Base

# The length of the vectors the cache holds: bge-small's, and the fake embedder's.
DIMENSIONS: Final = 384
CACHE_REASON: Final = "embedding_cache"

log = structlog.get_logger(__name__)


class EmbeddingCacheRow(Base):
    """One cached vector (`ai.embedding_cache`); written once, never changed.

    Attributes:
        model: The id the vector is stored under, its pooling included.
        text_sha256: The SHA-256 of the exact text that was embedded.
        embedding: The vector.
        created_at: When it was cached.
    """

    __tablename__ = "embedding_cache"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    model: Mapped[str] = mapped_column(primary_key=True)
    text_sha256: Mapped[bytes] = mapped_column(BYTEA, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(DIMENSIONS))
    created_at: Mapped[datetime]


class EmbeddingCache(Protocol):
    """Vectors of texts already embedded, by model and text."""

    async def get(self, model: str, texts: Sequence[str]) -> list[list[float] | None]:
        """Return each text's cached vector, in their order; `None` for a text not cached."""

    async def put(
        self, model: str, texts: Sequence[str], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Cache each text's vector; a text cached already keeps its vector."""


class MemoryEmbeddingCache:
    """A cache in this process's memory, for tests and short-lived tools."""

    def __init__(self) -> None:
        self._vectors: dict[tuple[str, bytes], tuple[float, ...]] = {}

    def __len__(self) -> int:
        return len(self._vectors)

    async def get(self, model: str, texts: Sequence[str]) -> list[list[float] | None]:
        """Return each text's cached vector, in their order; `None` for a text not cached."""
        found = (self._vectors.get((model, text_digest(text))) for text in texts)
        return [None if vector is None else list(vector) for vector in found]

    async def put(
        self, model: str, texts: Sequence[str], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Cache each text's vector; a text cached already keeps its vector.

        Raises:
            ValueError: If there is not one vector of 384 values per text.
        """
        for text, vector in _pairs(texts, vectors):
            self._vectors.setdefault((model, text_digest(text)), float32(vector))


class DatabaseEmbeddingCache:
    """The cache in `ai.embedding_cache`, read and written in `system` transactions of its own.

    Args:
        sessions: The session factory; the clock it carries dates new rows.
    """

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def get(self, model: str, texts: Sequence[str]) -> list[list[float] | None]:
        """Return each text's cached vector, in their order; `None` for a text not cached.

        All the texts are read in one transaction. When the database cannot be read, every text
        misses and the failure is logged.
        """
        if not texts:
            return []
        digests = [text_digest(text) for text in texts]
        try:
            cached = await self._read(model, set(digests))
        except (SQLAlchemyError, OSError) as error:
            log.warning("embedding_cache_read_failed", model=model, error=type(error).__name__)
            return [None] * len(texts)
        return [None if digest not in cached else list(cached[digest]) for digest in digests]

    async def put(
        self, model: str, texts: Sequence[str], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Cache each text's vector; a text cached already keeps its vector.

        All the rows are written in one transaction. When the database cannot be written, the
        failure is logged and nothing is cached.

        Raises:
            ValueError: If there is not one vector of 384 values per text.
        """
        rows = {text_digest(text): float32(vector) for text, vector in _pairs(texts, vectors)}
        if not rows:
            return
        try:
            await self._write(model, rows)
        except (SQLAlchemyError, OSError) as error:
            log.warning("embedding_cache_write_failed", model=model, error=type(error).__name__)

    async def _read(self, model: str, digests: set[bytes]) -> dict[bytes, tuple[float, ...]]:
        query = select(EmbeddingCacheRow.text_sha256, EmbeddingCacheRow.embedding).where(
            EmbeddingCacheRow.model == model, EmbeddingCacheRow.text_sha256.in_(digests)
        )
        async with transaction(self._sessions, system_context(CACHE_REASON)) as session:
            rows = (await session.execute(query)).all()
            return {digest: float32(vector) for digest, vector in rows}

    async def _write(self, model: str, rows: dict[bytes, tuple[float, ...]]) -> None:
        async with transaction(self._sessions, system_context(CACHE_REASON)) as session:
            created_at = session_clock(session).now()
            values = [
                {
                    "model": model,
                    "text_sha256": digest,
                    "embedding": list(vector),
                    "created_at": created_at,
                }
                for digest, vector in rows.items()
            ]
            # Rows are never changed: a text cached meanwhile by another process keeps its row.
            statement = pg_insert(EmbeddingCacheRow).values(values).on_conflict_do_nothing()
            await session.execute(statement)


def text_digest(text: str) -> bytes:
    """Return the SHA-256 of a text's UTF-8 bytes, the cache's key for it."""
    return hashlib.sha256(text.encode("utf-8")).digest()


def float32(vector: Sequence[float]) -> tuple[float, ...]:
    """Return a vector's values rounded to float32, the precision vectors are kept in."""
    return struct.unpack(f"<{len(vector)}f", struct.pack(f"<{len(vector)}f", *vector))


def _pairs(
    texts: Sequence[str], vectors: Sequence[Sequence[float]]
) -> list[tuple[str, Sequence[float]]]:
    """Return the texts with their vectors, checked to match one for one.

    Raises:
        ValueError: If there is not one vector of 384 values per text.
    """
    if len(texts) != len(vectors):
        raise ValueError(f"{len(vectors)} vectors were given for {len(texts)} texts.")
    if any(len(vector) != DIMENSIONS for vector in vectors):
        raise ValueError(f"Cached vectors have {DIMENSIONS} values.")
    return list(zip(texts, vectors, strict=True))
