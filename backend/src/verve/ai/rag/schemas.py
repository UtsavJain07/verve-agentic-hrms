"""Request and response bodies of policy answers, and the words their fields take.

The web client is generated from these schemas, so their class names are part of the API.
"""

import uuid
from datetime import date
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant

QUESTION_MIN: Final = 3
QUESTION_MAX: Final = 500
HISTORY_MAX: Final = 2
HISTORY_ANSWER_MAX: Final = 1200
# The most characters of a passage's start shown beside it, and of a quoted sentence.
SNIPPET_MAX: Final = 300
QUOTE_MAX: Final = 300
FEEDBACK_NOTE_MAX: Final = 500

Question = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=QUESTION_MIN, max_length=QUESTION_MAX)
]


class RetrievalMode(StrEnum):
    """How the passages were found, from both stages reranked down to none at all.

    `hybrid_*` when the question had a vector, `keyword_*` when it had none (embeddings
    unavailable or switched off); `*_reranked` when the reranker ordered the passages.
    """

    HYBRID_RERANKED = "hybrid_reranked"
    HYBRID_FUSED = "hybrid_fused"
    KEYWORD_RERANKED = "keyword_reranked"
    KEYWORD_ONLY = "keyword_only"
    NONE = "none"


class Degradation(StrEnum):
    """Something that did not work as usual while answering, and was worked around."""

    EMBEDDINGS_UNAVAILABLE = "embeddings_unavailable"
    RERANKER_UNAVAILABLE = "reranker_unavailable"
    LLM_UNAVAILABLE = "llm_unavailable"
    QUOTA_EXHAUSTED = "quota_exhausted"
    BUDGET_EXCEEDED = "budget_exceeded"
    GROUNDING_LEXICAL = "grounding_lexical"


class AbstainReason(StrEnum):
    """Why a question got no answer: nothing found, nothing close enough, or nothing that held."""

    LOW_SCORE = "low_score"
    NO_RESULTS = "no_results"
    NOT_COVERED = "not_covered"


class WithheldReason(StrEnum):
    """Why a sentence of an answer was withheld instead of shown.

    `no_citation`: it cites no source. `unknown_citation`: it cites a number that is not one of
    the sources. `number_not_found`: a number in it appears in none of the sources it cites.
    `low_support`: the sources it cites do not support it well enough. `leakage`: it repeats
    the system's own instructions. `secrets`: it repeats something shaped like a secret.
    """

    NO_CITATION = "no_citation"
    UNKNOWN_CITATION = "unknown_citation"
    NUMBER_NOT_FOUND = "number_not_found"
    LOW_SUPPORT = "low_support"
    LEAKAGE = "leakage"
    SECRETS = "secrets"


class ThresholdSource(StrEnum):
    """Where an abstention threshold comes from.

    `provisional`: a starting value, not tuned yet. `fake`: tuned on recordings of the demo
    models. `calibrated`: tuned on recordings of the real models.
    """

    PROVISIONAL = "provisional"
    FAKE = "fake"
    CALIBRATED = "calibrated"


class FeedbackReason(StrEnum):
    """Why an answer did not help."""

    WRONG = "wrong"
    INCOMPLETE = "incomplete"
    NOT_CITED = "not_cited"
    OUTDATED = "outdated"
    OTHER = "other"


class AskTurn(BaseModel):
    """An earlier question of the conversation, and the answer it got.

    Attributes:
        question: The question.
        answer: The answer's text, up to 1,200 characters.
    """

    question: Question
    answer: Annotated[str, StringConstraints(strip_whitespace=True, max_length=HISTORY_ANSWER_MAX)]


class AskRequest(BaseModel):
    """A question about the policies.

    Attributes:
        question: The question, 3 to 500 characters.
        history: Up to two earlier turns, oldest first, for a question that leans on them.
        document_id: Ask about this document only, when given.
    """

    question: Question
    history: list[AskTurn] = Field(default_factory=list, max_length=HISTORY_MAX)
    document_id: uuid.UUID | None = None


class Highlight(BaseModel):
    """Where a cited sentence is in its document version's text: `text[start:end]`.

    Attributes:
        start: The offset of its first character.
        end: The offset after its last character.
    """

    start: int = Field(ge=0)
    end: int = Field(ge=0)


class SentenceCitation(BaseModel):
    """A source a sentence cites, and the sentence of that source that supports it.

    Attributes:
        n: The source's number.
        quote: The source's sentence that supports the cited sentence best, up to 300
            characters.
        highlight: Where that sentence is in the version's text; `null` when no sentence of the
            source shares a word with the cited one.
    """

    n: int = Field(ge=1)
    quote: str
    highlight: Highlight | None


class AnswerSentence(BaseModel):
    """A sentence of an answer that passed its checks and was shown.

    Attributes:
        index: Its position in the answer, from 0, counting withheld sentences too.
        text: The sentence, with its `[n]` citations.
        citations: The sources it cites.
    """

    index: int = Field(ge=0)
    text: str
    citations: list[SentenceCitation]


class AnswerSource(BaseModel):
    """A numbered source of an answer: a passage of a document version.

    Attributes:
        n: Its number, which the answer's `[n]` citations refer to.
        chunk_id: The passage.
        version_id: Its document version.
        document_id: Its document.
        doc_key: The document's key.
        title: The version's title.
        version_number: The version's number.
        effective_from: When the version took effect.
        section_path: The headings above the passage.
        page: The page it starts on, in a PDF.
        char_start: Where the passage starts in the version's text.
        char_end: Where it ends.
        snippet: The start of its text, up to 300 characters.
    """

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
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    snippet: str


class AnswerFeedback(BaseModel):
    """Whether an answer helped, and if not, why.

    Attributes:
        helpful: Whether it helped.
        reason: Why it did not; only when `helpful` is `false`.
        note: Anything else, up to 500 characters.
    """

    helpful: bool
    reason: FeedbackReason | None = None
    note: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=FEEDBACK_NOTE_MAX)]
        | None
    ) = None

    @model_validator(mode="after")
    def _reason_only_when_unhelpful(self) -> Self:
        if self.reason is not None and self.helpful:
            raise ValueError("Give a reason only when the answer did not help.")
        # A note of spaces only says nothing.
        if self.note == "":
            self.note = None
        return self


class Answer(BaseModel):
    """A stored answer to one of your questions: what was shown, and your feedback.

    Attributes:
        id: The answer's id.
        asked_at: When the question was asked.
        question: The question as asked.
        rewritten_question: The question as it was searched for, when it was rewritten from
            the conversation.
        document_id: The document the question was about, when it was about one.
        retrieval_mode: How the passages were found.
        text: The sentences shown, together.
        sentences: The sentences shown, with their citations.
        sources: The numbered sources.
        withheld: How many sentences were withheld for failing their checks.
        abstained: Whether the question got the abstention instead of an answer.
        abstain_reason: Why, when it did.
        degraded: What did not work as usual.
        model: The model that wrote the answer, if one did.
        feedback: Your feedback, once given.
        feedback_at: When you gave it.
    """

    id: uuid.UUID
    asked_at: Instant
    question: str
    rewritten_question: str | None
    document_id: uuid.UUID | None
    retrieval_mode: RetrievalMode
    text: str
    sentences: list[AnswerSentence]
    sources: list[AnswerSource]
    withheld: int = Field(ge=0)
    abstained: bool
    abstain_reason: AbstainReason | None
    degraded: list[Degradation]
    model: str | None
    feedback: AnswerFeedback | None
    feedback_at: Instant | None


class StageHit(BaseModel):
    """A passage one stage of the search found, at its rank.

    Attributes:
        chunk_id: The passage.
        version_id: Its document version.
        document_id: Its document.
        doc_key: The document's key.
        title: The version's title.
        version_number: The version's number.
        section_path: The headings above the passage.
        rank: Its rank in the stage, from 1.
        score: The stage's score for it, higher is better: cosine similarity for the vector
            stage, `ts_rank_cd` for the keyword stage, the RRF score once fused, the reranker's
            score once reranked.
        capped: Whether the selection passed over it because two passages of its section were
            chosen already.
        snippet: The start of its text, up to 300 characters.
    """

    chunk_id: uuid.UUID
    version_id: uuid.UUID
    document_id: uuid.UUID
    doc_key: str
    title: str
    version_number: int = Field(ge=1)
    section_path: list[str]
    rank: int = Field(ge=1)
    score: float
    capped: bool
    snippet: str


class AbstentionCheck(BaseModel):
    """Whether the best passage scored high enough to answer from.

    Attributes:
        abstain: Whether the question gets the abstention instead of an answer.
        reason: Why it does, when it does.
        top_score: The best score of the retrieval mode, if any passage was found.
        threshold: The score needed to answer.
        source: Where the threshold comes from.
    """

    abstain: bool
    reason: AbstainReason | None
    top_score: float | None
    threshold: float | None
    source: ThresholdSource | None


class SearchExplain(BaseModel):
    """What each stage of the search found for a question, for the search playground.

    Attributes:
        question: The question searched for.
        mode: How the passages were found.
        vector: The vector stage's passages.
        keyword: The keyword stage's passages.
        fused: Both stages fused.
        reranked: The fused passages the reranker scored, in its order; empty without it.
        selected: The passages an answer would cite, at most two from one section.
        abstention: Whether the question would get an answer.
        degraded: What did not work as usual.
        embedding_model: The model the question was embedded with, if it was.
        reranker_model: The reranker, if it scored the passages.
        timings_ms: How long each stage took.
    """

    question: str
    mode: RetrievalMode
    vector: list[StageHit]
    keyword: list[StageHit]
    fused: list[StageHit]
    reranked: list[StageHit]
    selected: list[StageHit]
    abstention: AbstentionCheck
    degraded: list[Degradation]
    embedding_model: str | None
    reranker_model: str | None
    timings_ms: dict[str, int]
