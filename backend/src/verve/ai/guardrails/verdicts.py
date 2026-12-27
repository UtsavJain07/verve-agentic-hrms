"""What a check says about one sentence of an answer, or about the asker's message."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class GuardCheck(StrEnum):
    """Which check spoke.

    `leakage` and `secrets` read an answer's sentences for the assistant's instructions and for
    credentials; `tool_scope` refuses an MCP client a tool outside its token's scopes or the
    person's role; `safety` is the safety classifier's verdict on a flagged message.
    """

    INPUT = "input"
    NUMBERS = "numbers"
    CITATIONS = "citations"
    SCOPE = "scope"
    SUPPORT = "support"
    LEAKAGE = "leakage"
    SECRETS = "secrets"
    TOOL_SCOPE = "tool_scope"
    SAFETY = "safety"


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
