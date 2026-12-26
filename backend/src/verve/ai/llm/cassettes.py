"""Recorded model calls, so a stack can answer from recordings without reaching a provider.

Every recording is found by the SHA-256 of its canonical request: JSON with sorted keys, no
whitespace, UTF-8.

- A chat call's request holds its purpose, tier, pinned model, prompt (id, version, SHA-256 of
  the prompt file), messages, tools, response schema, temperature and longest answer, and its
  replica only when it is above 0 (a repeat of an otherwise identical request, recorded apart).
  The served model, the run and user ids, the deadline, the budget class and whether the call
  streams stay out, so failover and streaming never change it.
- An embedding is recorded one text at a time: `{"format", "op": "embed", "model", "kind",
  "text"}`, the text exactly as sent (a question's instruction prefix included) and the model as
  vectors are stored under (its pooling included).
- A rerank score is recorded one pair at a time: `{"format", "op": "rerank", "model", "query",
  "passage"}`.

One recording per text or pair means that batching, cached vectors and another set of candidates
never change what is looked up.

A suite of recordings is a folder (`<root>/<suite>/`) holding:

- `chat/<request_sha256>.json`: one file per chat call, its canonical request pretty-printed for
  review, the response (text, streamed pieces, tool calls, finish reason, usage and, only when
  there were any, the tool calls that could not be used), who served it (provider, model, and
  whether the live providers or the fake one answered) and the day it was recorded;
- `embed.jsonl` and `rerank.jsonl`: one line per text or pair, sorted by digest, holding digests,
  the vector (384 little-endian float32 values in base64) or the raw score (as `repr` writes it,
  so a replay is exact) and the source; never the text itself;
- `spool/`: the lines each recording process appended (`<op>.<host>.<pid>.jsonl`), which `tidy`
  merges into the sorted files.

No recording holds a header, a key, a URL, an account id or a path.

Which recording stands for a request, when there are several: a newer one replaces an older one,
except that a fake recording never replaces a live one; live recordings of one request that
disagree are a conflict, which lookups and `tidy` refuse. A store writes a recording only when it
changes something: it never writes over a live recording, and it skips one it holds already.

Which recordings answer a lookup: any, except while recordings both replay and record
(`replay_or_record`) with the live providers as the source. Then a fake recording counts as
missing, so the live answer is asked for and recorded over it, while a live recording still
answers; re-recording live replaces the fake recordings one by one and resumes where it stopped.
Recording with the fake source replays every recording, and a strict `replay` too.

`EmptyCassetteStore` holds no recording: every lookup misses and nothing is kept. `Recordings`
says how an embed or rerank call uses a store in the gateway's mode.
"""

import base64
import difflib
import hashlib
import json
import math
import os
import re
import socket
import struct
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol, Self

from verve.ai.llm.errors import CassetteMiss
from verve.ai.llm.types import EmbedKind, LLMRequest, Message, ToolCall, Usage
from verve.core.clock import SystemTicker, Ticker
from verve.core.config import CASSETTE_SUITE_PATTERN, LlmMode, RecordSource

CASSETTE_FORMAT: Final = 1
# The suite every replayed stack reads after its own: the seed corpus's passages.
CORPUS_SUITE: Final = "corpus"
CHAT: Final = "chat"
EMBED: Final = "embed"
RERANK: Final = "rerank"
SPOOL_FOLDER: Final = "spool"
SUITE_NAME: Final = re.compile(CASSETTE_SUITE_PATTERN)
HEX_DIGEST: Final = re.compile(r"^[0-9a-f]{64}$")
FLOAT32: Final = struct.Struct("<f")
# How much a strict miss shows: the lines of a chat request's diff, each line's characters, and
# the characters of an embedded or reranked text.
MISS_DIFF_LINES: Final = 40
MISS_LINE_CHARACTERS: Final = 200
MISS_TEXT_CHARACTERS: Final = 80
HOST_DIGEST_BYTES: Final = 4

CHAT_FIELDS: Final = frozenset(
    {"format", "request_sha256", "operation", "request", "response", "served_by", "recorded_on"}
)
RESPONSE_FIELDS: Final = frozenset({"text", "deltas", "tool_calls", "finish_reason", "usage"})
# A response field written only when it holds something, so recordings without it stay as they are.
BAD_TOOL_CALLS: Final = "bad_tool_calls"
OPTIONAL_RESPONSE_FIELDS: Final = frozenset({BAD_TOOL_CALLS})
USAGE_FIELDS: Final = frozenset({"input_tokens", "output_tokens"})
SERVED_BY_FIELDS: Final = frozenset({"provider", "model", "source"})
TOOL_CALL_FIELDS: Final = frozenset({"id", "name", "args"})
VECTOR_FIELDS: Final = frozenset(
    {"request_sha256", "model", "kind", "text_sha256", "vector_f32le", "source"}
)
SCORE_FIELDS: Final = frozenset(
    {"request_sha256", "model", "query_sha256", "passage_sha256", "score_raw", "source"}
)


class CassetteFormatError(ValueError):
    """A recording does not follow the cassette format."""


class CassetteConflict(ValueError):
    """Live recordings of one request disagree, so neither can stand for it."""


@dataclass(frozen=True, slots=True)
class ChatRecording:
    """A recorded chat call: what came back, and who answered it.

    Attributes:
        text: The answer.
        deltas: The streamed pieces in order; one piece for a call that did not stream.
        tool_calls: The tools it asked to call.
        finish_reason: Why the model stopped.
        usage: The tokens used.
        provider: The provider that answered.
        model: The model that answered.
        source: Whether the live providers or the fake one answered.
        bad_tool_calls: What was wrong with each tool call that could not be used, as the
            provider's reply said; a replay repairs them as the recording run did.
    """

    text: str
    deltas: tuple[str, ...]
    tool_calls: tuple[ToolCall, ...]
    finish_reason: str
    usage: Usage
    provider: str
    model: str
    source: RecordSource
    bad_tool_calls: tuple[str, ...] = ()


# The lines of embed.jsonl and rerank.jsonl.


@dataclass(frozen=True, slots=True)
class VectorLine:
    """One recorded vector, as a line of `embed.jsonl`.

    Attributes:
        request_sha256: The digest of the text's canonical request.
        model: The id the vector is stored under.
        kind: Whether the text is a passage or a question.
        text_sha256: The digest of the text.
        vector: The vector, as float32 values.
        source: Whether the live provider or the fake one answered.
    """

    request_sha256: str
    model: str
    kind: EmbedKind
    text_sha256: str
    vector: tuple[float, ...]
    source: RecordSource

    @property
    def value(self) -> tuple[float, ...]:
        """What was recorded: the vector."""
        return self.vector

    def as_json(self) -> dict[str, Any]:
        """Return the line's JSON object."""
        packed = struct.pack(f"<{len(self.vector)}f", *self.vector)
        return {
            "request_sha256": self.request_sha256,
            "model": self.model,
            "kind": self.kind.value,
            "text_sha256": self.text_sha256,
            "vector_f32le": base64.b64encode(packed).decode("ascii"),
            "source": self.source.value,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> Self:
        """Read a line's JSON object.

        Raises:
            CassetteFormatError: If it does not follow the format.
        """
        _expect_fields(value, VECTOR_FIELDS, "an embed line")
        return cls(
            request_sha256=_digest(value, "request_sha256"),
            model=_text(value, "model"),
            kind=_member(EmbedKind, value, "kind"),
            text_sha256=_digest(value, "text_sha256"),
            vector=_vector(value["vector_f32le"]),
            source=_member(RecordSource, value, "source"),
        )


@dataclass(frozen=True, slots=True)
class ScoreLine:
    """One recorded rerank score, as a line of `rerank.jsonl`.

    Attributes:
        request_sha256: The digest of the pair's canonical request.
        model: The reranker.
        query_sha256: The digest of the query.
        passage_sha256: The digest of the passage.
        score_raw: The score as the provider gave it, before the model's transform.
        source: Whether the live provider or the fake one answered.
    """

    request_sha256: str
    model: str
    query_sha256: str
    passage_sha256: str
    score_raw: float
    source: RecordSource

    @property
    def value(self) -> float:
        """What was recorded: the raw score."""
        return self.score_raw

    def as_json(self) -> dict[str, Any]:
        """Return the line's JSON object."""
        return {
            "request_sha256": self.request_sha256,
            "model": self.model,
            "query_sha256": self.query_sha256,
            "passage_sha256": self.passage_sha256,
            "score_raw": self.score_raw,
            "source": self.source.value,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> Self:
        """Read a line's JSON object.

        Raises:
            CassetteFormatError: If it does not follow the format.
        """
        _expect_fields(value, SCORE_FIELDS, "a rerank line")
        return cls(
            request_sha256=_digest(value, "request_sha256"),
            model=_text(value, "model"),
            query_sha256=_digest(value, "query_sha256"),
            passage_sha256=_digest(value, "passage_sha256"),
            score_raw=_score(value["score_raw"]),
            source=_member(RecordSource, value, "source"),
        )


# Where recordings are kept.


class CassetteStore(Protocol):
    """Recordings of model calls, looked up by their canonical requests."""

    def get_chat(self, request: Mapping[str, Any]) -> ChatRecording | None:
        """Return the recording of a canonical chat request (see `chat_request`), if any."""

    def put_chat(self, request: Mapping[str, Any], recording: ChatRecording) -> None:
        """Keep the recording of a canonical chat request."""

    def chat_miss(self, request: Mapping[str, Any]) -> CassetteMiss:
        """Return the error for a chat request without a recording, with its nearest one's diff."""

    def get_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[list[float] | None]:
        """Return each text's recorded vector, in their order; `None` for a text not recorded."""

    def find_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[VectorLine | None]:
        """Return each text's recorded line, with its source; `None` for a text not recorded."""

    def put_vectors(
        self,
        model: str,
        kind: EmbedKind,
        texts: Sequence[str],
        vectors: Sequence[Sequence[float]],
        *,
        source: RecordSource,
    ) -> None:
        """Keep each text's vector."""

    def get_scores(self, model: str, query: str, passages: Sequence[str]) -> list[float | None]:
        """Return each pair's recorded raw score, in the passages' order; `None` if not recorded."""

    def find_scores(
        self, model: str, query: str, passages: Sequence[str]
    ) -> list[ScoreLine | None]:
        """Return each pair's recorded line, with its source; `None` for a pair not recorded."""

    def put_scores(
        self,
        model: str,
        query: str,
        passages: Sequence[str],
        scores: Sequence[float],
        *,
        source: RecordSource,
    ) -> None:
        """Keep each pair's raw score."""


class EmptyCassetteStore:
    """A store without recordings: every lookup misses, and nothing put is kept."""

    def get_chat(self, request: Mapping[str, Any]) -> ChatRecording | None:
        """Miss."""
        del request
        return None

    def put_chat(self, request: Mapping[str, Any], recording: ChatRecording) -> None:
        """Keep nothing."""
        del request, recording

    def chat_miss(self, request: Mapping[str, Any]) -> CassetteMiss:
        """Return the miss: there is nothing to compare the request with."""
        return CassetteMiss(CHAT, canonical_sha256(request), "This store holds no recording.")

    def get_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[list[float] | None]:
        """Miss every text."""
        del model, kind
        return [None] * len(texts)

    def find_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[VectorLine | None]:
        """Miss every text."""
        del model, kind
        return [None] * len(texts)

    def put_vectors(
        self,
        model: str,
        kind: EmbedKind,
        texts: Sequence[str],
        vectors: Sequence[Sequence[float]],
        *,
        source: RecordSource,
    ) -> None:
        """Keep nothing."""
        del model, kind, texts, vectors, source

    def get_scores(self, model: str, query: str, passages: Sequence[str]) -> list[float | None]:
        """Miss every pair."""
        del model, query
        return [None] * len(passages)

    def find_scores(
        self, model: str, query: str, passages: Sequence[str]
    ) -> list[ScoreLine | None]:
        """Miss every pair."""
        del model, query
        return [None] * len(passages)

    def put_scores(
        self,
        model: str,
        query: str,
        passages: Sequence[str],
        scores: Sequence[float],
        *,
        source: RecordSource,
    ) -> None:
        """Keep nothing."""
        del model, query, passages, scores, source


@dataclass(frozen=True, slots=True)
class Recordings:
    """How an embed or rerank call uses recordings, in the gateway's mode.

    Attributes:
        store: The recordings.
        replay: Whether a recording answers a text or pair before the provider is asked.
        record: Whether what the provider answers is written to the store.
        source: Who answers what is recorded: the live providers or the fake one.
    """

    store: CassetteStore
    replay: bool
    record: bool
    source: RecordSource

    @property
    def strict(self) -> bool:
        """Whether a text or pair without a recording is an error (`replay`)."""
        return self.replay and not self.record

    @classmethod
    def for_mode(cls, store: CassetteStore, mode: LlmMode, source: RecordSource) -> Self | None:
        """Return how a mode uses recordings; `None` for `live` and `fake`, which use none."""
        uses = {
            LlmMode.RECORD: (False, True),
            LlmMode.REPLAY: (True, False),
            LlmMode.REPLAY_OR_RECORD: (True, True),
        }
        if mode not in uses:
            return None
        replay, record = uses[mode]
        return cls(store=store, replay=replay, record=record, source=source)


# Canonical requests and their digests.


def canonical_sha256(value: Mapping[str, Any]) -> str:
    """Return the hex SHA-256 of a value's canonical JSON: sorted keys, no whitespace, UTF-8."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def text_sha256(text: str) -> str:
    """Return the hex SHA-256 of a text's UTF-8 bytes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chat_request(
    request: LLMRequest,
    *,
    prompt_sha256: str,
    messages: Sequence[Message],
    response_schema: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the canonical form of a chat call, which its recording is found by.

    The served model, the run and user ids, the deadline, the budget class and whether the call
    streams stay out, so failover and streaming never change it. The replica appears only when
    it is above 0, so a first request keeps the digest it was recorded under before replicas
    existed, and a repeat of it gets a recording of its own.

    Args:
        request: The caller's request.
        prompt_sha256: The SHA-256 of the prompt file the request names.
        messages: Every message sent: the rendered prompt's, then the request's own.
        response_schema: The strict JSON schema of a structured call; `None` for plain text.

    Returns:
        The canonical request.
    """
    canonical: dict[str, Any] = {
        "format": CASSETTE_FORMAT,
        "op": CHAT,
        "purpose": request.purpose.value,
        "tier": None if request.tier is None else request.tier.value,
        "model": request.model,
        "prompt": {
            "id": request.prompt.id,
            "version": request.prompt.version,
            "sha256": prompt_sha256,
        },
        "messages": [canonical_message(message) for message in messages],
        "tools": [tool.model_dump(mode="json") for tool in request.tools],
        "response_schema": None if response_schema is None else dict(response_schema),
        "temperature": request.temperature,
        "max_output_tokens": request.max_output_tokens,
    }
    if request.replica > 0:
        canonical["replica"] = request.replica
    return canonical


def canonical_message(message: Message) -> dict[str, Any]:
    """Return a message's canonical form.

    The tool calls an assistant asked for and the call a tool's message answers appear only when
    present, so a conversation without tools keeps the digest it was recorded under.
    """
    canonical: dict[str, Any] = {"role": message.role.value, "content": message.content}
    if message.tool_calls:
        canonical["tool_calls"] = [
            {"id": call.id, "name": call.name, "args": call.args} for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        canonical["tool_call_id"] = message.tool_call_id
    return canonical


def chat_request_sha256(
    request: LLMRequest,
    *,
    prompt_sha256: str,
    messages: Sequence[Message],
    response_schema: Mapping[str, Any] | None = None,
) -> str:
    """Return the SHA-256 of a chat call's canonical form (see `chat_request`), in hex."""
    canonical = chat_request(
        request, prompt_sha256=prompt_sha256, messages=messages, response_schema=response_schema
    )
    return canonical_sha256(canonical)


def embed_request(model: str, kind: EmbedKind, text: str) -> dict[str, Any]:
    """Return the canonical form of one text's embedding.

    Args:
        model: The id vectors are stored under, its pooling included.
        kind: Whether the text is a passage or a question.
        text: The text exactly as sent, a question's instruction prefix included.

    Returns:
        The canonical request.
    """
    return {
        "format": CASSETTE_FORMAT,
        "op": EMBED,
        "model": model,
        "kind": kind.value,
        "text": text,
    }


def rerank_request(model: str, query: str, passage: str) -> dict[str, Any]:
    """Return the canonical form of one pair's rerank score."""
    return {
        "format": CASSETTE_FORMAT,
        "op": RERANK,
        "model": model,
        "query": query,
        "passage": passage,
    }


# Strict misses.


def embed_miss(model: str, kind: EmbedKind, text: str) -> CassetteMiss:
    """Return the error for a text whose vector is not recorded."""
    digest = canonical_sha256(embed_request(model, kind, text))
    detail = f"Model {model}, kind {kind.value}, text {_preview(text)}."
    return CassetteMiss(EMBED, digest, detail)


def rerank_miss(model: str, query: str, passage: str) -> CassetteMiss:
    """Return the error for a pair whose score is not recorded."""
    digest = canonical_sha256(rerank_request(model, query, passage))
    detail = f"Model {model}, query {_preview(query)}, passage {_preview(passage)}."
    return CassetteMiss(RERANK, digest, detail)


def _preview(text: str) -> str:
    """Return the start of a text, quoted, for a miss's message."""
    return repr(text[:MISS_TEXT_CHARACTERS])


# Which of a request's recorded lines stands.


type RecordedLine = VectorLine | ScoreLine


def resolve[LineT: RecordedLine](older: LineT | None, newer: Sequence[LineT]) -> LineT | None:
    """Return the recording that stands for a request.

    A newer recording replaces an older one, so a live recording replaces a fake one, except
    that a fake recording never replaces a live one. Among the newer ones, a live one wins over
    the fake ones; fake ones are computed again and again, so the last of them wins, while live
    ones that disagree, in the sorted file or the spools, are a conflict.

    Args:
        older: The recording in the suite's sorted file, if any.
        newer: The recordings in its spools, oldest first.

    Returns:
        The recording, or `None` when there is none.

    Raises:
        CassetteConflict: If live recordings of the request disagree.
    """
    live = [line for line in newer if line.source is RecordSource.LIVE]
    if older is not None and older.source is RecordSource.LIVE:
        live = [older, *live]
    if len({line.value for line in live}) > 1:
        raise CassetteConflict(
            f"Live recordings of request {live[0].request_sha256} disagree; delete all but one."
        )
    if live:
        return live[-1]
    return newer[-1] if newer else older


def answered_by(sources: Iterable[RecordSource]) -> RecordSource | None:
    """Return who answered a call that several recordings served, for its ledger row.

    `fake` when the fake provider answered any of them, since one such answer is enough to make
    the call measure nothing; else `live` when there was any; `None` for none.
    """
    seen = set(sources)
    if RecordSource.FAKE in seen:
        return RecordSource.FAKE
    return RecordSource.LIVE if RecordSource.LIVE in seen else None


def fake_is_missing(mode: LlmMode | None, source: RecordSource | None) -> bool:
    """Whether lookups pass over fake recordings: while replaying and recording from live models.

    Args:
        mode: The gateway's mode; `None` when the store serves no gateway.
        source: Who answers what is not recorded yet; `None` when any source may be recorded.
    """
    return mode is LlmMode.REPLAY_OR_RECORD and source is RecordSource.LIVE


def _replaces(current: RecordedLine | None, new: RecordedLine) -> bool:
    """Whether a new recording changes what stands for its request."""
    if current is None:
        return True
    if current.source is RecordSource.LIVE:
        # A live recording stays: a stand-in never replaces it, and the model said it already.
        return False
    return new.source is RecordSource.LIVE or current.value != new.value


class _LineIndex[LineT: RecordedLine]:
    """The recorded lines of one operation in one suite: its sorted file, then its spools.

    Args:
        folder: The suite's folder.
        operation: `embed` or `rerank`.
        parse: Reads one line's JSON object.
    """

    def __init__(
        self, folder: Path, operation: str, parse: Callable[[Mapping[str, Any]], LineT]
    ) -> None:
        self._folder = folder
        self._operation = operation
        self._parse = parse
        self._older: dict[str, LineT] = {}
        self._newer: dict[str, list[LineT]] = {}
        self._signature: tuple[tuple[str, int, int], ...] | None = None

    def find(self, digest: str, *, live_only: bool = False) -> LineT | None:
        """Return the recording that stands for a request, reading new spool lines on a miss.

        With `live_only`, a fake recording standing for it is a miss as well.
        """
        if self._signature is None:
            self._load()
        found = self._resolved(digest, live_only=live_only)
        if found is None and self._files_changed():
            self._load()
            found = self._resolved(digest, live_only=live_only)
        return found

    def add(self, line: LineT) -> None:
        """Count a line this process just appended to its spool."""
        self._newer.setdefault(line.request_sha256, []).append(line)

    def _resolved(self, digest: str, *, live_only: bool) -> LineT | None:
        found = resolve(self._older.get(digest), self._newer.get(digest, []))
        if live_only and found is not None and found.source is RecordSource.FAKE:
            return None
        return found

    def _load(self) -> None:
        self._signature = self._current_signature()
        self._older = {}
        for line in read_lines(sorted_file(self._folder, self._operation), self._parse):
            self._older[line.request_sha256] = line
        self._newer = {}
        for spool in spool_files(self._folder, self._operation):
            for line in read_lines(spool, self._parse):
                self._newer.setdefault(line.request_sha256, []).append(line)

    def _files_changed(self) -> bool:
        return self._current_signature() != self._signature

    def _current_signature(self) -> tuple[tuple[str, int, int], ...]:
        files = [sorted_file(self._folder, self._operation)]
        files += spool_files(self._folder, self._operation)
        return tuple(
            (path.name, status.st_size, status.st_mtime_ns)
            for path in files
            if (status := _status(path)) is not None
        )


class FileCassetteStore:
    """Recordings kept in files: chat calls one file each, vectors and scores one line each.

    Lookups search the read suites in order; writes go to the store's own suite. Concurrent
    writers never collide: a chat file is written under a temporary name and renamed, and each
    process appends its lines to a spool of its own, which `tidy` later merges.

    Args:
        root: The folder of the suites, such as `evals/cassettes`.
        suite: The suite recordings are written to and looked up in first.
        read_suites: The suites looked up, in order; the suite, then `corpus`, when omitted.
        source: The only source the store may write recordings of; any when omitted.
        mode: The mode of the gateway the store serves. In `replay_or_record` with the live
            source, lookups pass over fake recordings (see `fake_is_missing`); in every other
            mode, and when omitted, any recording answers.
        ticker: Tells the day a chat call is recorded on; the system's when omitted.

    Raises:
        ValueError: If a suite's name is not lower-case words joined by hyphens.
    """

    def __init__(  # noqa: PLR0913 - keyword-only after the folder and the suite
        self,
        root: Path,
        suite: str,
        *,
        read_suites: Sequence[str] | None = None,
        source: RecordSource | None = None,
        mode: LlmMode | None = None,
        ticker: Ticker | None = None,
    ) -> None:
        suites = (suite, CORPUS_SUITE) if read_suites is None else tuple(read_suites)
        self._root = root
        self._suite = suite
        self._source = source
        self._live_only = fake_is_missing(mode, source)
        self._read_suites = tuple(dict.fromkeys(suites))
        self._ticker = ticker or SystemTicker()
        self._folders = {name: suite_folder(root, name) for name in (suite, *self._read_suites)}
        self._vectors = {
            name: _LineIndex(folder, EMBED, VectorLine.from_json)
            for name, folder in self._folders.items()
        }
        self._scores = {
            name: _LineIndex(folder, RERANK, ScoreLine.from_json)
            for name, folder in self._folders.items()
        }
        self._lock = threading.Lock()

    @property
    def suite(self) -> str:
        """The suite recordings are written to."""
        return self._suite

    @property
    def read_suites(self) -> tuple[str, ...]:
        """The suites looked up, in order."""
        return self._read_suites

    @property
    def source(self) -> RecordSource | None:
        """The only source the store writes recordings of; `None` for any."""
        return self._source

    @property
    def live_only(self) -> bool:
        """Whether lookups pass over fake recordings, so the live answer is recorded over them."""
        return self._live_only

    def get_chat(self, request: Mapping[str, Any]) -> ChatRecording | None:
        """Return the recording of a canonical chat request, from the first suite holding one.

        While the store is `live_only`, a fake recording is passed over.

        Raises:
            CassetteFormatError: If the recording does not follow the format.
        """
        digest = canonical_sha256(request)
        for name in self._read_suites:
            path = chat_file(self._folders[name], digest)
            if not path.is_file():
                continue
            recording = read_chat_file(path).recording
            if not (self._live_only and recording.source is RecordSource.FAKE):
                return recording
        return None

    def put_chat(self, request: Mapping[str, Any], recording: ChatRecording) -> None:
        """Write a chat call's recording into the suite, unless it changes nothing there.

        A live recording is never written over, and the same recording is not written again,
        so its recording day stays. A live recording replaces a fake one through a temporary
        file renamed into place, as every chat file is written.

        Raises:
            ValueError: If the recording's source is not the store's.
        """
        self._check_source(recording.source)
        digest = canonical_sha256(request)
        path = chat_file(self._folders[self._suite], digest)
        if path.is_file():
            current = read_chat_file(path).recording
            if current.source is RecordSource.LIVE or current == recording:
                return
        document = chat_document(request, recording, recorded_on=self._ticker.utc_day().isoformat())
        _write_atomically(path, _pretty_json(document))

    def chat_miss(self, request: Mapping[str, Any]) -> CassetteMiss:
        """Return the error for a chat request without a recording.

        Its detail is a unified diff of the request against the recording of the same purpose
        and prompt that differs least, or says that there is none.
        """
        digest = canonical_sha256(request)
        nearest = self._nearest_chat(request)
        prompt = request.get("prompt") or {}
        if nearest is None:
            detail = (
                f"No recording of prompt {prompt.get('id')} for purpose {request.get('purpose')} "
                f"in the suites {', '.join(self._read_suites)}."
            )
        else:
            suite, recorded = nearest
            detail = (
                f"The nearest recording, {canonical_sha256(recorded)} in the suite {suite}, "
                f"differs:\n{request_diff(recorded, request)}"
            )
        return CassetteMiss(CHAT, digest, detail)

    def get_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[list[float] | None]:
        """Return each text's recorded vector, in their order; `None` for a text not recorded.

        While the store is `live_only`, a fake recording counts as not recorded.
        """
        lines = self.find_vectors(model, kind, texts)
        return [None if line is None else list(line.vector) for line in lines]

    def find_vectors(
        self, model: str, kind: EmbedKind, texts: Sequence[str]
    ) -> list[VectorLine | None]:
        """Return each text's recorded line, with its source; `None` for a text not recorded.

        While the store is `live_only`, a fake recording counts as not recorded.
        """
        return [
            self._find(self._vectors, canonical_sha256(embed_request(model, kind, text)))
            for text in texts
        ]

    def put_vectors(
        self,
        model: str,
        kind: EmbedKind,
        texts: Sequence[str],
        vectors: Sequence[Sequence[float]],
        *,
        source: RecordSource,
    ) -> None:
        """Append each text's vector to this process's spool, unless it changes nothing.

        Raises:
            ValueError: If there is not one vector per text, a value is not a finite number, or
                the source is not the store's.
        """
        self._check_source(source)
        if len(texts) != len(vectors):
            raise ValueError(f"{len(vectors)} vectors were given for {len(texts)} texts.")
        lines = [
            VectorLine(
                request_sha256=canonical_sha256(embed_request(model, kind, text)),
                model=model,
                kind=kind,
                text_sha256=text_sha256(text),
                vector=_float32_values(vector),
                source=source,
            )
            for text, vector in zip(texts, vectors, strict=True)
        ]
        self._append(self._vectors[self._suite], EMBED, lines)

    def get_scores(self, model: str, query: str, passages: Sequence[str]) -> list[float | None]:
        """Return each pair's recorded raw score, in the passages' order; `None` if not recorded.

        While the store is `live_only`, a fake recording counts as not recorded.
        """
        lines = self.find_scores(model, query, passages)
        return [None if line is None else line.score_raw for line in lines]

    def find_scores(
        self, model: str, query: str, passages: Sequence[str]
    ) -> list[ScoreLine | None]:
        """Return each pair's recorded line, with its source; `None` for a pair not recorded.

        While the store is `live_only`, a fake recording counts as not recorded.
        """
        return [
            self._find(self._scores, canonical_sha256(rerank_request(model, query, passage)))
            for passage in passages
        ]

    def put_scores(
        self,
        model: str,
        query: str,
        passages: Sequence[str],
        scores: Sequence[float],
        *,
        source: RecordSource,
    ) -> None:
        """Append each pair's raw score to this process's spool, unless it changes nothing.

        Raises:
            ValueError: If there is not one score per passage, a score is not a finite number, or
                the source is not the store's.
        """
        self._check_source(source)
        if len(passages) != len(scores):
            raise ValueError(f"{len(scores)} scores were given for {len(passages)} passages.")
        lines = [
            ScoreLine(
                request_sha256=canonical_sha256(rerank_request(model, query, passage)),
                model=model,
                query_sha256=text_sha256(query),
                passage_sha256=text_sha256(passage),
                score_raw=_finite(score),
                source=source,
            )
            for passage, score in zip(passages, scores, strict=True)
        ]
        self._append(self._scores[self._suite], RERANK, lines)

    def _check_source(self, source: RecordSource) -> None:
        if self._source is not None and source is not self._source:
            raise ValueError(
                f"This store keeps {self._source.value} recordings, not {source.value} ones."
            )

    def _find[LineT: RecordedLine](
        self, indexes: Mapping[str, _LineIndex[LineT]], digest: str
    ) -> LineT | None:
        for name in self._read_suites:
            line = indexes[name].find(digest, live_only=self._live_only)
            if line is not None:
                return line
        return None

    def _append[LineT: RecordedLine](
        self, index: _LineIndex[LineT], operation: str, lines: Sequence[LineT]
    ) -> None:
        with self._lock:
            changes = [line for line in lines if _replaces(index.find(line.request_sha256), line)]
            changes = list({line.request_sha256: line for line in changes}.values())
            if not changes:
                return
            spool = own_spool(self._folders[self._suite], operation)
            spool.parent.mkdir(parents=True, exist_ok=True)
            with spool.open("a", encoding="utf-8") as file:
                file.writelines(_compact_json(line.as_json()) + "\n" for line in changes)
            for line in changes:
                index.add(line)

    def _nearest_chat(self, request: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
        """Return the suite and request of the recording that differs least from `request`."""
        best: tuple[int, str, dict[str, Any]] | None = None
        for name in self._read_suites:
            for path in chat_files(self._folders[name]):
                recorded = read_chat_file(path).request
                if not _same_prompt(recorded, request):
                    continue
                distance = _diff_size(recorded, request)
                if best is None or distance < best[0]:
                    best = (distance, name, recorded)
        return None if best is None else (best[1], best[2])


# Files and folders.


@dataclass(frozen=True, slots=True)
class ChatFile:
    """A chat recording file, read.

    Attributes:
        request: The canonical request.
        recording: What came back, and who answered.
        recorded_on: The day it was recorded, as ISO text.
    """

    request: dict[str, Any]
    recording: ChatRecording
    recorded_on: str


def suite_folder(root: Path, suite: str) -> Path:
    """Return a suite's folder.

    Raises:
        ValueError: If the name is not lower-case words joined by hyphens (a path is refused).
    """
    if not SUITE_NAME.fullmatch(suite):
        raise ValueError(f"{suite!r} is not a suite name: use lower-case words joined by hyphens.")
    return root / suite


def chat_file(folder: Path, digest: str) -> Path:
    """Return the file of a chat recording in a suite."""
    return folder / CHAT / f"{digest}.json"


def chat_files(folder: Path) -> list[Path]:
    """Return a suite's chat recording files, sorted by name."""
    return sorted((folder / CHAT).glob("*.json"))


def sorted_file(folder: Path, operation: str) -> Path:
    """Return a suite's sorted file of an operation's lines: `embed.jsonl` or `rerank.jsonl`."""
    return folder / f"{operation}.jsonl"


def spool_files(folder: Path, operation: str) -> list[Path]:
    """Return a suite's spools of an operation's lines, sorted by name."""
    return sorted((folder / SPOOL_FOLDER).glob(f"{operation}.*.jsonl"))


def own_spool(folder: Path, operation: str) -> Path:
    """Return this process's spool of an operation's lines in a suite.

    It is named after the operation, a digest of the host's name (no machine name reaches a
    file) and the process id.
    """
    host = hashlib.blake2b(socket.gethostname().encode("utf-8"), digest_size=HOST_DIGEST_BYTES)
    return folder / SPOOL_FOLDER / f"{operation}.{host.hexdigest()}.{os.getpid()}.jsonl"


def chat_document(
    request: Mapping[str, Any], recording: ChatRecording, *, recorded_on: str
) -> dict[str, Any]:
    """Return the JSON object of a chat recording file.

    The bad tool calls are written only when there were any, so a recording without them reads
    as it always has.
    """
    response: dict[str, Any] = {
        "text": recording.text,
        "deltas": list(recording.deltas),
        "tool_calls": [call.model_dump(mode="json") for call in recording.tool_calls],
        "finish_reason": recording.finish_reason,
        "usage": recording.usage.model_dump(mode="json"),
    }
    if recording.bad_tool_calls:
        response[BAD_TOOL_CALLS] = list(recording.bad_tool_calls)
    return {
        "format": CASSETTE_FORMAT,
        "request_sha256": canonical_sha256(request),
        "operation": CHAT,
        "request": dict(request),
        "response": response,
        "served_by": {
            "provider": recording.provider,
            "model": recording.model,
            "source": recording.source.value,
        },
        "recorded_on": recorded_on,
    }


def read_chat_file(path: Path) -> ChatFile:
    """Read a chat recording file.

    Raises:
        CassetteFormatError: If it does not follow the format or is not the request it is named
            after.
    """
    document = _json_object(path.read_text(encoding="utf-8"), path.name)
    _expect_fields(document, CHAT_FIELDS, path.name)
    if document["format"] != CASSETTE_FORMAT or document["operation"] != CHAT:
        raise CassetteFormatError(f"{path.name} is not a chat recording of format 1.")
    if _digest(document, "request_sha256") != path.stem:
        raise CassetteFormatError(f"{path.name} holds the recording of another request.")
    request = document["request"]
    if not isinstance(request, dict):
        raise CassetteFormatError(f"{path.name} has no request object.")
    return ChatFile(
        request=request,
        recording=_recording(document["response"], document["served_by"], path.name),
        recorded_on=_text(document, "recorded_on"),
    )


def read_lines[LineT: RecordedLine](
    path: Path, parse: Callable[[Mapping[str, Any]], LineT]
) -> Iterator[LineT]:
    """Yield the lines of a JSONL file of recordings, in order; nothing when there is no file.

    Raises:
        CassetteFormatError: If a line does not follow the format.
    """
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as file:
        for number, text in enumerate(file, start=1):
            if not text.strip():
                continue
            try:
                yield parse(_json_object(text, path.name))
            except CassetteFormatError as error:
                raise CassetteFormatError(f"{path.name}, line {number}: {error}") from error


# Diffs of chat requests.


def request_diff(recorded: Mapping[str, Any], requested: Mapping[str, Any]) -> str:
    """Return a unified diff of two canonical chat requests, cut to 40 lines.

    The messages are shown line by line, so a changed sentence of a prompt shows as that line.
    """
    lines = difflib.unified_diff(
        _review_lines(recorded),
        _review_lines(requested),
        fromfile="recorded",
        tofile="requested",
        n=1,
        lineterm="",
    )
    shown = [_cut_line(line) for _, line in zip(range(MISS_DIFF_LINES), lines, strict=False)]
    return "\n".join(shown)


def _review_lines(request: Mapping[str, Any]) -> list[str]:
    shown = dict(request)
    messages = request.get("messages")
    if isinstance(messages, list):
        shown["messages"] = [_review_message(message) for message in messages]
    return json.dumps(shown, sort_keys=True, indent=2, ensure_ascii=False).splitlines()


def _review_message(message: object) -> object:
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return {**message, "content": message["content"].splitlines()}
    return message


def _diff_size(recorded: Mapping[str, Any], requested: Mapping[str, Any]) -> int:
    """Count the lines a diff of two requests adds or removes."""
    lines = difflib.unified_diff(
        _review_lines(recorded), _review_lines(requested), n=0, lineterm=""
    )
    return sum(
        1 for line in lines if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )


def _same_prompt(recorded: Mapping[str, Any], requested: Mapping[str, Any]) -> bool:
    """Whether two chat requests have the same purpose and prompt id."""

    def key(request: Mapping[str, Any]) -> tuple[object, object]:
        prompt = request.get("prompt")
        return request.get("purpose"), prompt.get("id") if isinstance(prompt, dict) else None

    return key(recorded) == key(requested)


def _cut_line(line: str) -> str:
    if len(line) <= MISS_LINE_CHARACTERS:
        return line
    return line[: MISS_LINE_CHARACTERS - 1] + "…"


# Tidying a suite.


@dataclass(frozen=True, slots=True)
class TidyResult:
    """What `tidy` did to a suite.

    Attributes:
        suite: The suite.
        vectors: The lines of `embed.jsonl` after the merge.
        scores: The lines of `rerank.jsonl` after the merge.
        spools: The spool files merged and deleted.
    """

    suite: str
    vectors: int
    scores: int
    spools: int


def tidy(root: Path, suite: str) -> TidyResult:
    """Merge a suite's spools into its sorted files, then delete them.

    For each request the recording that stands for it is kept (see `resolve`); the sorted
    files are rewritten in digest order. Nothing is written when live recordings of one request
    disagree. Leftover temporary chat files of an interrupted write are deleted too.

    Args:
        root: The folder of the suites.
        suite: The suite to tidy.

    Returns:
        What was merged.

    Raises:
        CassetteConflict: If live recordings of one request disagree.
        CassetteFormatError: If a line does not follow the format.
        ValueError: If the suite's name is invalid.
    """
    folder = suite_folder(root, suite)
    vectors = _merged(folder, EMBED, VectorLine.from_json)
    scores = _merged(folder, RERANK, ScoreLine.from_json)
    spools = spool_files(folder, EMBED) + spool_files(folder, RERANK)
    for operation, lines in ((EMBED, vectors), (RERANK, scores)):
        if lines or sorted_file(folder, operation).exists():
            text = "".join(_compact_json(line.as_json()) + "\n" for line in lines)
            _write_atomically(sorted_file(folder, operation), text)
    for path in spools:
        path.unlink()
    for path in (folder / CHAT).glob(".*.tmp"):
        path.unlink()
    spool_folder = folder / SPOOL_FOLDER
    if spool_folder.is_dir() and not any(spool_folder.iterdir()):
        spool_folder.rmdir()
    return TidyResult(suite=suite, vectors=len(vectors), scores=len(scores), spools=len(spools))


def _merged[LineT: RecordedLine](
    folder: Path, operation: str, parse: Callable[[Mapping[str, Any]], LineT]
) -> list[LineT]:
    """Return the lines that stand for each request of an operation, in digest order."""
    older = {
        line.request_sha256: line for line in read_lines(sorted_file(folder, operation), parse)
    }
    newer: dict[str, list[LineT]] = {}
    for spool in spool_files(folder, operation):
        for line in read_lines(spool, parse):
            newer.setdefault(line.request_sha256, []).append(line)
    merged = []
    for digest in sorted(older.keys() | newer.keys()):
        kept = resolve(older.get(digest), newer.get(digest, []))
        if kept is not None:
            merged.append(kept)
    return merged


# Reading and writing values.


def _recording(response: object, served_by: object, name: str) -> ChatRecording:
    if not isinstance(response, dict) or not isinstance(served_by, dict):
        raise CassetteFormatError(f"{name} has no response or no served_by object.")
    _expect_fields(
        response, RESPONSE_FIELDS, f"{name}'s response", optional=OPTIONAL_RESPONSE_FIELDS
    )
    _expect_fields(served_by, SERVED_BY_FIELDS, f"{name}'s served_by")
    usage = response["usage"]
    if not isinstance(usage, dict):
        raise CassetteFormatError(f"{name}'s response has no usage object.")
    _expect_fields(usage, USAGE_FIELDS, f"{name}'s usage")
    deltas = response["deltas"]
    calls = response["tool_calls"]
    if not isinstance(deltas, list) or not all(isinstance(piece, str) for piece in deltas):
        raise CassetteFormatError(f"{name}'s deltas are not a list of texts.")
    if not isinstance(calls, list):
        raise CassetteFormatError(f"{name}'s tool calls are not a list.")
    bad_calls = _bad_tool_calls(response, name)
    try:
        return ChatRecording(
            text=_text(response, "text"),
            deltas=tuple(deltas),
            tool_calls=tuple(_tool_call(call, name) for call in calls),
            finish_reason=_text(response, "finish_reason"),
            usage=Usage.model_validate(usage),
            provider=_text(served_by, "provider"),
            model=_text(served_by, "model"),
            source=_member(RecordSource, served_by, "source"),
            bad_tool_calls=bad_calls,
        )
    except ValueError as error:
        raise CassetteFormatError(f"{name}: {error}") from error


def _bad_tool_calls(response: Mapping[str, Any], name: str) -> tuple[str, ...]:
    """Return a response's bad tool calls: none when the field is absent, else a list of texts.

    The field is written only when it holds something, so an empty list is refused too: each
    recording has one form.
    """
    if BAD_TOOL_CALLS not in response:
        return ()
    problems = response[BAD_TOOL_CALLS]
    if (
        not isinstance(problems, list)
        or not problems
        or not all(isinstance(problem, str) for problem in problems)
    ):
        raise CassetteFormatError(f"{name}'s bad tool calls are not a non-empty list of texts.")
    return tuple(problems)


def _tool_call(value: object, name: str) -> ToolCall:
    if not isinstance(value, dict):
        raise CassetteFormatError(f"{name} has a tool call that is not an object.")
    _expect_fields(value, TOOL_CALL_FIELDS, f"{name}'s tool call")
    return ToolCall.model_validate(value)


def _json_object(text: str, name: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise CassetteFormatError(f"{name} is not valid JSON: {error.msg}.") from error
    if not isinstance(value, dict):
        raise CassetteFormatError(f"{name} does not hold a JSON object.")
    return value


def _expect_fields(
    value: Mapping[str, Any],
    fields: frozenset[str],
    what: str,
    *,
    optional: frozenset[str] = frozenset(),
) -> None:
    """Refuse a value that lacks one of `fields` or has a field outside them and `optional`."""
    keys = set(value)
    missing, extra = sorted(fields - keys), sorted(keys - fields - optional)
    if missing or extra:
        raise CassetteFormatError(f"{what} lacks {missing} or has unknown fields {extra}.")


def _digest(value: Mapping[str, Any], field: str) -> str:
    digest = value[field]
    if not isinstance(digest, str) or not HEX_DIGEST.fullmatch(digest):
        raise CassetteFormatError(f"{field} is not a lower-case hex SHA-256.")
    return digest


def _text(value: Mapping[str, Any], field: str) -> str:
    text = value[field]
    if not isinstance(text, str):
        raise CassetteFormatError(f"{field} is not a text.")
    return text


def _member[EnumT: (EmbedKind, RecordSource)](
    enum: type[EnumT], value: Mapping[str, Any], field: str
) -> EnumT:
    try:
        return enum(value[field])
    except ValueError as error:
        raise CassetteFormatError(f"{field} is not one of {[m.value for m in enum]}.") from error


def _vector(value: object) -> tuple[float, ...]:
    if not isinstance(value, str):
        raise CassetteFormatError("vector_f32le is not a text.")
    try:
        packed = base64.b64decode(value, validate=True)
    except ValueError as error:
        raise CassetteFormatError("vector_f32le is not base64.") from error
    if not packed or len(packed) % FLOAT32.size:
        raise CassetteFormatError("vector_f32le does not hold whole float32 values.")
    vector = tuple(number for (number,) in FLOAT32.iter_unpack(packed))
    if not all(math.isfinite(number) for number in vector):
        raise CassetteFormatError("vector_f32le holds a value that is not a finite number.")
    return vector


def _score(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CassetteFormatError("score_raw is not a number.")
    if not math.isfinite(value):
        raise CassetteFormatError("score_raw is not a finite number.")
    return float(value)


def _float32_values(vector: Sequence[float]) -> tuple[float, ...]:
    """Return the values as float32, as they are recorded, refusing what is not a finite number."""
    if not vector:
        raise ValueError("A vector has at least one value.")
    values = tuple(_finite(value) for value in vector)
    return struct.unpack(f"<{len(values)}f", struct.pack(f"<{len(values)}f", *values))


def _finite(value: float) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("A recorded value must be a finite number.")
    return number


def _compact_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _pretty_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _write_atomically(path: Path, text: str) -> None:
    """Write a file under a temporary name in its folder, then rename it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _status(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except FileNotFoundError:
        return None
