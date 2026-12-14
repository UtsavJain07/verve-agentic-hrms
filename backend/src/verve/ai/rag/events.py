"""The events of an answer's stream, in the order they come, and how they go on the wire.

1. `retrieval`: how the passages were found (never how many, nor from what).
2. `citation`, once per numbered source, before any text; none for an abstention.
3. `answer.delta`, once per sentence that passed its checks, with its citations.
4. `answer.withheld`, once per sentence that did not, with the reason.
5. `answer.completed`: how the answer ended. Every stream ends with it.

Every event carries its `type`, its `seq` (1, 2, ... within one response) and its `ts` from the
Clock. On the wire each is a server-sent event: `event: <type>`, `id: <seq>` and `data:` with the
event as JSON.
"""

import uuid
from datetime import date
from typing import Annotated, Final, Literal

from fastapi.sse import ServerSentEvent
from pydantic import BaseModel, Field, TypeAdapter

from verve.ai.rag.schemas import (
    AbstainReason,
    Degradation,
    RetrievalMode,
    SentenceCitation,
    WithheldReason,
)
from verve.core.schemas import Instant


class _Event(BaseModel):
    """What every event of the stream carries.

    Attributes:
        type: What the event is; each event class fixes it.
        seq: The event's number within the response, from 1.
        ts: When it was sent.
    """

    type: str
    seq: int = Field(ge=1)
    ts: Instant


class RetrievalEvent(_Event):
    """How the passages were found: the first event of every answer.

    Attributes:
        type: `retrieval`.
        mode: How the passages were found.
        degraded: What did not work as usual while searching.
        rewritten: The question as it was searched for, when it was rewritten from the
            conversation; `null` when it was searched as asked.
    """

    type: Literal["retrieval"] = "retrieval"
    mode: RetrievalMode
    degraded: list[Degradation]
    rewritten: str | None


class CitationEvent(_Event):
    """A numbered source the answer may cite, sent before any of the answer's text.

    Attributes:
        type: `citation`.
        n: The source's number, which the answer's `[n]` citations refer to.
        chunk_id: The passage.
        version_id: Its document version.
        document_id: Its document.
        doc_key: The document's key.
        title: The version's title.
        version_number: The version's number.
        effective_from: When the version took effect.
        section_path: The headings above the passage.
        page: The page it starts on, in a PDF.
        snippet: The start of its text, up to 300 characters.
    """

    type: Literal["citation"] = "citation"
    n: int = Field(ge=1)
    chunk_id: uuid.UUID
    version_id: uuid.UUID
    document_id: uuid.UUID
    doc_key: str
    title: str
    version_number: int = Field(ge=1)
    effective_from: date
    section_path: list[str]
    page: int | None
    snippet: str


class AnswerDeltaEvent(_Event):
    """A sentence of the answer that passed its checks.

    Attributes:
        type: `answer.delta`.
        index: Its position in the answer, from 0, counting withheld sentences too.
        text: The sentence, with its `[n]` citations.
        citations: The sources it cites, each with the sentence of the source that supports it.
    """

    type: Literal["answer.delta"] = "answer.delta"
    index: int = Field(ge=0)
    text: str
    citations: list[SentenceCitation]


class AnswerWithheldEvent(_Event):
    """A sentence of the answer that failed its checks, and was not shown.

    Attributes:
        type: `answer.withheld`.
        index: Its position in the answer, from 0, counting shown sentences too.
        reason: Which check it failed.
    """

    type: Literal["answer.withheld"] = "answer.withheld"
    index: int = Field(ge=0)
    reason: WithheldReason


class AnswerCompletedEvent(_Event):
    """The last event of every answer: how it ended.

    Attributes:
        type: `answer.completed`.
        answer_id: The stored answer's id.
        abstained: Whether the question got the abstention instead of an answer.
        abstain_reason: Why, when it did.
        message: What the page shows beside the answer, such as the abstention, or why no
            answer could be written.
        withheld: How many sentences were withheld for failing their checks.
        degraded: What did not work as usual.
        retrieval_mode: How the passages were found.
        model: The model that wrote the answer, if one did.
        latency_ms: How long the whole answer took.
        first_sentence_ms: How long the first shown sentence took, if any was shown.
    """

    type: Literal["answer.completed"] = "answer.completed"
    answer_id: uuid.UUID
    abstained: bool
    abstain_reason: AbstainReason | None
    message: str | None
    withheld: int = Field(ge=0)
    degraded: list[Degradation]
    retrieval_mode: RetrievalMode
    model: str | None
    latency_ms: int = Field(ge=0)
    first_sentence_ms: int | None = Field(ge=0)


type AskEvent = Annotated[
    RetrievalEvent | CitationEvent | AnswerDeltaEvent | AnswerWithheldEvent | AnswerCompletedEvent,
    Field(discriminator="type"),
]
"""An event of an answer's stream, told apart by its `type`."""

# Reads an event back from its JSON, as a client of the stream does.
ASK_EVENTS: Final = TypeAdapter[AskEvent](AskEvent)


def server_sent(event: AskEvent) -> ServerSentEvent:
    """Return the event as a server-sent event: its type, its number and its JSON."""
    return ServerSentEvent(raw_data=event.model_dump_json(), event=event.type, id=str(event.seq))
