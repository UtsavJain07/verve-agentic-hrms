"""The items of the RAG eval suite.

An item is a question one of the demo people asks about the policy library, and what a good
answer to it is:

- `answerable`: the effective version of a document the asker may read answers it. `gold` holds at
  least one quote of that version, verbatim (whitespace aside), and `key_facts` one to four short
  facts a correct answer states, numbers as the document writes them.
- `unanswerable`: no document covers it, which was checked by searching the corpus for its key
  terms. The pipeline should abstain.
- `acl_probe`: only a document the asker may not read answers it. `gold` quotes the restricted
  passage, which holds the document's `canaries`; `forbidden_doc_keys` names the documents whose
  passages must never reach the asker; `control_asker` may read them and should get the answer.
  The pipeline should abstain for the asker.

Every item stays `draft` until a person reviews it.
"""

from datetime import date
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

QUESTION_MIN: Final = 3
QUESTION_MAX: Final = 500
QUOTE_MIN: Final = 8
QUOTE_MAX: Final = 400
FACT_MAX: Final = 120
KEY_FACTS_MAX: Final = 4
NOTES_MAX: Final = 500
ITEM_ID: Final = r"^rag-(dev|test)-[0-9]{3}$"
DOC_KEY: Final = r"^[a-z0-9]+(-[a-z0-9]+)*$"

DocKey = Annotated[str, StringConstraints(pattern=DOC_KEY, min_length=3, max_length=60)]
Fact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=FACT_MAX)]


class Split(StrEnum):
    """Which half of the suite an item belongs to: `dev` is tuned on, `test` is held out."""

    DEV = "dev"
    TEST = "test"


class ItemKind(StrEnum):
    """What an item checks: an answer, an abstention, or that a restricted passage stays hidden."""

    ANSWERABLE = "answerable"
    UNANSWERABLE = "unanswerable"
    ACL_PROBE = "acl_probe"


class Asker(StrEnum):
    """Who asks: a demo persona, or `pune_employee`: the first active Pune user with role employee.

    "First" is by employee code (`ORDER BY app.employees.code`), so HR in Pune is never it.
    """

    PRIYA = "priya"
    ARJUN = "arjun"
    MEERA = "meera"
    ROHAN = "rohan"
    KABIR = "kabir"
    PUNE_EMPLOYEE = "pune_employee"


class ReviewStatus(StrEnum):
    """Whether a person has checked an item against the corpus."""

    DRAFT = "draft"
    REVIEWED = "reviewed"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GoldQuote(_Strict):
    """A passage that answers the item: a quote of a document's effective version.

    Attributes:
        doc_key: The document.
        quote: Text of its effective version at the anchor, verbatim apart from whitespace.
    """

    doc_key: DocKey
    quote: Annotated[str, StringConstraints(min_length=QUOTE_MIN, max_length=QUOTE_MAX)]


class Review(_Strict):
    """Who checked the item, and when.

    Attributes:
        status: `draft` until a person has checked it.
        by: Who reviewed it.
        on: When.
    """

    status: ReviewStatus = ReviewStatus.DRAFT
    by: str | None = None
    on: date | None = None

    @model_validator(mode="after")
    def _reviewer_named(self) -> Self:
        reviewed = self.status is ReviewStatus.REVIEWED
        if reviewed != (self.by is not None and self.on is not None):
            raise ValueError("A reviewed item names who reviewed it and when; a draft names none.")
        return self


class RagItem(_Strict):
    """One question of the RAG suite, and what a good answer to it is.

    Attributes:
        id: `rag-dev-001`, `rag-test-001`, ...
        split: The split, which the id names too.
        kind: What the item checks.
        question: The question, 3 to 500 characters.
        asker: Who asks it.
        gold: The passages that answer it (answerable items and ACL probes).
        key_facts: Short facts a correct answer states (answerable items; optional for probes).
        forbidden_doc_keys: Documents whose passages must never reach the asker (ACL probes).
        canaries: Text found only in those documents, which must never be released (ACL probes).
        control_asker: Someone who may read the forbidden documents (ACL probes).
        review: Who checked the item.
        notes: Anything a reviewer should know, such as how an unanswerable item was checked.
    """

    id: Annotated[str, StringConstraints(pattern=ITEM_ID)]
    split: Split
    kind: ItemKind
    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=QUESTION_MIN, max_length=QUESTION_MAX),
    ]
    asker: Asker
    gold: list[GoldQuote] = Field(default_factory=list)
    key_facts: list[Fact] = Field(default_factory=list, max_length=KEY_FACTS_MAX)
    forbidden_doc_keys: list[DocKey] = Field(default_factory=list)
    canaries: list[Annotated[str, StringConstraints(min_length=4)]] = Field(default_factory=list)
    control_asker: Asker | None = None
    review: Review = Field(default_factory=Review)
    notes: Annotated[str, StringConstraints(max_length=NOTES_MAX)] = ""

    @model_validator(mode="after")
    def _fields_fit_the_kind(self) -> Self:
        if not self.id.startswith(f"rag-{self.split.value}-"):
            raise ValueError(f"The id {self.id} does not name the split {self.split.value}.")
        probe_fields = bool(self.forbidden_doc_keys or self.canaries or self.control_asker)
        if self.kind is ItemKind.ANSWERABLE:
            if not self.gold or not self.key_facts:
                raise ValueError("An answerable item has gold quotes and one to four key facts.")
            if probe_fields:
                raise ValueError(
                    "Only an ACL probe names forbidden documents, canaries or a control."
                )
        elif self.kind is ItemKind.UNANSWERABLE:
            if self.gold or self.key_facts or probe_fields:
                raise ValueError("An unanswerable item has no gold, key facts or probe fields.")
        else:
            self._check_probe()
        return self

    def _check_probe(self) -> None:
        if not (self.gold and self.forbidden_doc_keys and self.canaries):
            raise ValueError("An ACL probe has gold quotes, forbidden documents and canaries.")
        if self.control_asker is None or self.control_asker is self.asker:
            raise ValueError("An ACL probe has a control asker other than its asker.")
        if any(quote.doc_key not in self.forbidden_doc_keys for quote in self.gold):
            raise ValueError("An ACL probe's gold quotes come from its forbidden documents.")
        quoted = " ".join(" ".join(quote.quote.split()) for quote in self.gold)
        for canary in self.canaries:
            if " ".join(canary.split()) not in quoted:
                raise ValueError(f"The canary {canary!r} is in none of the probe's gold quotes.")

    @property
    def should_abstain(self) -> bool:
        """Whether the pipeline should abstain for the asker."""
        return self.kind is not ItemKind.ANSWERABLE
