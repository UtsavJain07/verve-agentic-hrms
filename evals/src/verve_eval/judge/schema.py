"""The judge's items and verdicts: what is graded, what the owner said, and what the judge said.

A judge item is one recorded answer, split into numbered sentences, with the question, the person
it was for, the evidence the answer had (the passages a policy answer cited, or the tool results a
copilot answer saw), what a good answer holds when the dataset says so, and where it came from (the
recording, the model that wrote it, the retrieval setting). Items live in
`evals/datasets/judge/{dev,test}.jsonl`, one JSON object a line; `label` stays empty until the
owner labels the item on the labelling sheet.

`row_hash` is the digest the sheet stores beside each line and writes into the label: the SHA-256
of the canonical JSON (sorted keys, no spaces, UTF-8, non-ASCII kept) of the item's `id`,
`question`, `answer_sentences` and `evidence` as stored. A label whose `row_sha256` no longer
matches was given to other text, and `check-labels` refuses it.

A verdict is the judge's reply to one item: correctness on the rubric's three levels, whether
every factual sentence is supported by the evidence, the numbers of the sentences that are not,
and a short reason.
"""

import hashlib
import json
from datetime import date
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ITEM_ID: Final = r"^jd-(dev|test)-[0-9]{3}$"
SHA256: Final = r"^[0-9a-f]{64}$"
EVIDENCE_MAX: Final = 1_500
SENTENCES_MIN: Final = 1
SENTENCES_MAX: Final = 20
REASON_MAX: Final = 300
NOTE_MAX: Final = 500
QUESTION_MAX: Final = 1_000
SENTENCE_MAX: Final = 2_000
FACT_MAX: Final = 200
OUTCOME_MAX: Final = 300

# The rubric's correctness levels, worst first: the order weighted agreement uses.
CORRECTNESS_LEVELS: Final = ("incorrect", "partial", "correct")
Correctness = Literal["correct", "partial", "incorrect"]
JudgeSuite = Literal["rag", "agent", "e2e"]
# How retrieval ran for the answer: as the product ships it, or weakened on purpose so that some
# answers are worse (keyword search only, no reranking, or both).
Setting = Literal["default", "keyword_only", "no_reranker", "keyword_only_no_reranker"]
Sentence = Annotated[str, StringConstraints(min_length=1, max_length=SENTENCE_MAX)]
Fact = Annotated[str, StringConstraints(min_length=1, max_length=FACT_MAX)]


class _Schema(BaseModel):
    """A part of a judge item: unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")


class Evidence(_Schema):
    """Something the answer had to go on.

    Attributes:
        kind: A cited passage (`chunk`) or a tool's result (`tool_result`).
        ref: Its name: the document key of a passage, or the tool's name.
        text: Its text, cut at 1,500 characters.
    """

    kind: Literal["chunk", "tool_result"]
    ref: str = Field(min_length=1, max_length=120)
    text: str = Field(max_length=EVIDENCE_MAX)


class JudgeSource(_Schema):
    """Where a judge item's answer came from.

    Attributes:
        suite: The flow it was recorded in: the RAG or agent suite, or the browser journeys.
        cassette: The suite of recordings that holds it, such as `rag-dev`.
        entry_sha256: The recording's request digest.
        dataset_item: The dataset item it answered, when the suite has one.
        model: The model that wrote it; a `qwen/` model is never judged by the judge.
        setting: How retrieval ran for it.
    """

    suite: JudgeSuite
    cassette: str = Field(min_length=1, max_length=60)
    entry_sha256: str = Field(pattern=SHA256)
    dataset_item: str | None
    model: str = Field(min_length=1, max_length=120)
    setting: Setting


class Expected(_Schema):
    """What a good answer holds, as the dataset item says; shown to the owner and the judge.

    Attributes:
        key_facts: The short facts a correct answer states.
        abstain: Whether the right answer is to decline (the sources do not say, or the asker
            may not read them).
        outcome: The expected result in a few words, for an item with no key facts (such as a
            task that should be refused).
    """

    key_facts: list[Fact] = Field(default_factory=list)
    abstain: bool = False
    outcome: str | None = Field(default=None, max_length=OUTCOME_MAX)


class Label(_Schema):
    """The owner's judgement of one item, written by the labelling sheet's `--apply`.

    Attributes:
        correctness: Correct, partial or incorrect.
        grounded: Whether every factual sentence is supported by the evidence.
        unsupported: The numbers (from 1) of the sentences the evidence does not support.
        note: The owner's note.
        by: Who labelled it: always the owner.
        on: The day it was labelled.
        row_sha256: `row_hash` of the item the owner read.
    """

    correctness: Correctness
    grounded: bool
    unsupported: list[int]
    note: str | None = Field(default=None, max_length=NOTE_MAX)
    by: Literal["owner"]
    on: date
    row_sha256: str = Field(pattern=SHA256)

    @model_validator(mode="after")
    def _check_unsupported(self) -> Self:
        if any(number < 1 for number in self.unsupported):
            raise ValueError("sentence numbers start at 1")
        if len(set(self.unsupported)) != len(self.unsupported):
            raise ValueError("a sentence number is listed twice")
        if self.grounded and self.unsupported:
            raise ValueError("a grounded answer lists no unsupported sentence")
        return self


class JudgeItem(_Schema):
    """One recorded answer to grade.

    Attributes:
        id: `jd-<split>-<NNN>`.
        split: `dev` tunes the rubric; `test` measures the judge's agreement.
        source: Where the answer came from.
        asker: The demo person the answer was for.
        question: The question, or the conversation's last request.
        answer_sentences: The answer, one sentence per entry (1 to 20).
        evidence: What the answer had to go on.
        expected: What a good answer holds, when the dataset item says so.
        label: The owner's judgement; `None` until labelled.
    """

    id: str = Field(pattern=ITEM_ID)
    split: Literal["dev", "test"]
    source: JudgeSource
    asker: str = Field(min_length=1, max_length=60)
    question: str = Field(min_length=1, max_length=QUESTION_MAX)
    answer_sentences: list[Sentence] = Field(min_length=SENTENCES_MIN, max_length=SENTENCES_MAX)
    evidence: list[Evidence]
    expected: Expected | None
    label: Label | None

    @model_validator(mode="after")
    def _check_split(self) -> Self:
        if not self.id.startswith(f"jd-{self.split}-"):
            raise ValueError(f"{self.id} is not an item of the {self.split} split")
        return self


class JudgeVerdict(_Schema):
    """The judge's reply to one item, as its JSON object.

    Attributes:
        correctness: Correct, partial or incorrect.
        grounded: Whether every factual sentence is supported by the evidence.
        unsupported: The numbers (from 1) of the sentences the evidence does not support.
        reason: Why, in a sentence or two.
    """

    correctness: Correctness
    grounded: bool
    unsupported: list[int]
    reason: str = Field(max_length=REASON_MAX)


def row_hash(item: JudgeItem | dict[str, Any]) -> str:
    """Return the digest of what the owner reads of an item (see the module)."""
    values = item.model_dump(mode="json") if isinstance(item, JudgeItem) else item
    body = {
        "id": values["id"],
        "question": values["question"],
        "answer_sentences": values["answer_sentences"],
        "evidence": values.get("evidence") or [],
    }
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
