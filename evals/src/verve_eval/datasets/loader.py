"""Reading a split of the RAG suite, its SHA-256, and its gold passages in the seeded corpus.

A split is a JSONL file, `evals/datasets/rag/<split>.jsonl`, one item per line. Loading it checks
every item (`RagItem`), that ids are unique and belong to the split, and computes the split's
SHA-256: the items sorted by id, each as JSON with sorted keys and no whitespace, UTF-8, one per
line, each line ending with LF. Comments and blank lines are not allowed, so the file is the data.

`match_gold` then finds each gold quote among the passages of the seeded corpus (the chunks of each
document's effective version at the anchor): a quote must appear, whitespace aside, in at least one
passage of its document, or the load fails.
"""

import hashlib
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.knowledge.versions import effective_version_ids
from verve_eval.datasets.schema import ItemKind, RagItem, Split

# Raised when the items change what they mean, rather than only being added to or fixed.
DATASET_VERSION: Final = 1
DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "rag"
CORPUS_QUERY: Final = text(
    "SELECT c.id, d.doc_key, c.content FROM app.document_chunks c "
    "JOIN app.documents d ON d.id = c.document_id "
    "WHERE c.version_id = ANY(:versions) ORDER BY d.doc_key, c.ordinal"
)


class DatasetError(ValueError):
    """A split does not load: an item is invalid, repeated, or its gold is not in the corpus."""


@dataclass(frozen=True, slots=True)
class Dataset:
    """A loaded split.

    Attributes:
        split: The split.
        items: Its items, sorted by id.
        sha256: The split's SHA-256 (see the module).
        version: The dataset version.
    """

    split: Split
    items: tuple[RagItem, ...]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many items of each kind the split has."""
        return {kind.value: sum(item.kind is kind for item in self.items) for kind in ItemKind}


@dataclass(frozen=True, slots=True)
class CorpusChunk:
    """A passage of the seeded corpus.

    Attributes:
        chunk_id: The passage.
        doc_key: Its document.
        content: Its text.
    """

    chunk_id: uuid.UUID
    doc_key: str
    content: str


@dataclass(frozen=True, slots=True)
class ItemGold:
    """The passages that answer an item.

    Attributes:
        quotes: For each gold quote, in order, the passages that hold it.
    """

    quotes: tuple[frozenset[uuid.UUID], ...]

    @property
    def chunks(self) -> frozenset[uuid.UUID]:
        """Every passage that holds a gold quote."""
        return frozenset().union(*self.quotes)


def split_path(split: Split, root: Path = DATASETS_DIR) -> Path:
    """Return the file of a split."""
    return root / f"{split.value}.jsonl"


def load_split(split: Split, root: Path = DATASETS_DIR) -> Dataset:
    """Read and check a split.

    Raises:
        DatasetError: If a line is not a valid item of the split, or an id repeats.
    """
    path = split_path(split, root)
    items: list[RagItem] = []
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1] == "":
        lines.pop()
    for number, line in enumerate(lines, start=1):
        try:
            item = RagItem.model_validate_json(line)
        except ValidationError as error:
            raise DatasetError(f"{path.name}, line {number}: {_first_error(error)}") from error
        if item.split is not split:
            raise DatasetError(
                f"{path.name}, line {number}: {item.id} is not of the {split} split."
            )
        items.append(item)
    ids = [item.id for item in items]
    repeated = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
    if repeated:
        raise DatasetError(f"{path.name} repeats the ids {', '.join(repeated)}.")
    ordered = tuple(sorted(items, key=lambda item: item.id))
    return Dataset(split=split, items=ordered, sha256=split_sha256(ordered))


def split_sha256(items: Iterable[RagItem]) -> str:
    """Return the SHA-256 of items: sorted by id, sorted keys, no whitespace, UTF-8, LF."""
    lines = (
        json.dumps(
            item.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        + "\n"
        for item in sorted(items, key=lambda item: item.id)
    )
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def normalise_whitespace(value: str) -> str:
    """Return a text with every run of whitespace made one space, and none at either end."""
    return " ".join(value.split())


def match_gold(items: Sequence[RagItem], chunks: Sequence[CorpusChunk]) -> dict[str, ItemGold]:
    """Return, for each item with gold quotes, the passages that hold each quote.

    Raises:
        DatasetError: If a quote is in no passage of its document.
    """
    by_document: dict[str, list[tuple[uuid.UUID, str]]] = {}
    for chunk in chunks:
        by_document.setdefault(chunk.doc_key, []).append(
            (chunk.chunk_id, normalise_whitespace(chunk.content))
        )
    found: dict[str, ItemGold] = {}
    for item in items:
        if not item.gold:
            continue
        quotes = []
        for quote in item.gold:
            wanted = normalise_whitespace(quote.quote)
            holding = frozenset(
                chunk_id
                for chunk_id, content in by_document.get(quote.doc_key, [])
                if wanted in content
            )
            if not holding:
                raise DatasetError(
                    f"{item.id}: no passage of {quote.doc_key} holds the quote {quote.quote!r}."
                )
            quotes.append(holding)
        found[item.id] = ItemGold(quotes=tuple(quotes))
    return found


async def corpus_chunks(
    sessions: async_sessionmaker[AsyncSession], anchor: date
) -> list[CorpusChunk]:
    """Return the passages of every document's effective version at the anchor, as the system."""
    async with transaction(sessions, system_context("eval_gold")) as session:
        versions = await effective_version_ids(session, anchor)
        rows = (await session.execute(CORPUS_QUERY, {"versions": versions})).all()
    return [CorpusChunk(chunk_id=row[0], doc_key=row[1], content=row[2]) for row in rows]


def _first_error(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "item"
    return f"{where}: {first['msg']}"
