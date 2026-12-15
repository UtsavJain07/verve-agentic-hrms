"""What a check says about one sentence of an answer, or about the asker's message."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class GuardCheck(StrEnum):
    """Which check spoke."""

    INPUT = "input"
    NUMBERS = "numbers"
    CITATIONS = "citations"
    SCOPE = "scope"
    SUPPORT = "support"


class GuardAction(StrEnum):
    """What the assistant did about a failed check."""

    FLAG = "flag"
    REGENERATE = "regenerate"
    FALLBACK = "fallback"
    BLOCK = "block"


class Verdict(BaseModel):
    """One check's verdict on one sentence.

    Attributes:
        check: The check.
        ok: Whether the sentence passed it.
        detail: Why it failed, in a few words; empty when it passed.
        sentence: The sentence's index in the answer, when the verdict is about one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    check: GuardCheck
    ok: bool
    detail: str = Field(default="", max_length=300)
    sentence: int | None = Field(default=None, ge=0)


def passing(check: GuardCheck, sentence: int | None = None) -> Verdict:
    """Return the verdict of a sentence that passed `check`."""
    return Verdict(check=check, ok=True, sentence=sentence)
