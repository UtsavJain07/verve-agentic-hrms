"""Parsing a resume's text into a structured profile, on the fast tier.

`parse_resume` sends the text, marked as data, to the `recruiting.parse` prompt and reads the
answer as `ResumeProfileDraft` (one repair, then a failure). Code, not the model, then works out
the total years from the dated roles. The outcome keeps the contact details apart from the
profile, and records which model and prompt answered, so a stored profile says where it came
from.
"""

import datetime as dt
from dataclasses import dataclass
from typing import Final, Literal

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm import Gateway
from verve.ai.llm.errors import ModelOutputError
from verve.ai.llm.types import BudgetClass, LLMRequest, LLMResponse, PromptRef, Purpose, Tier
from verve.ai.recruiting.profile import (
    ResumeContact,
    ResumeProfile,
    ResumeProfileDraft,
    YearsResult,
    compute_total_years,
)
from verve.core.config import RecordSource

PARSE_PROMPT: Final = "recruiting.parse"
PARSE_PROMPT_VERSION: Final = 1
PARSE_MAX_OUTPUT_TOKENS: Final = 900
# The provider name of the fake models.
FAKE_PROVIDER: Final = "fake"

type CassetteUse = Literal["none", "hit", "recorded"]


@dataclass(frozen=True, slots=True)
class CallInfo:
    """Which model and prompt answered a recruiting call, as its stored rows record them.

    Attributes:
        model: The model that answered; `None` when no model did.
        prompt_id: The prompt, such as `recruiting.parse`.
        prompt_version: The prompt's version.
        request_sha256: The request's digest, the key of its recording; `None` without one.
        source: Who answered: the live providers or the fake (a replayed call, whoever answered
            its recording).
        cassette: How the recordings were used: `none`, `hit` or `recorded`.
    """

    model: str | None
    prompt_id: str
    prompt_version: int
    request_sha256: str | None = None
    source: RecordSource | None = None
    cassette: CassetteUse = "none"


@dataclass(frozen=True, slots=True)
class ParseOutcome:
    """What parsing one resume gave.

    Attributes:
        profile: The profile without contact details; `None` when the parse failed.
        contact: The contact details; `None` when the parse failed.
        years: The total years worked out from the dated roles.
        call: The model call that parsed it.
        error_code: Why the parse failed, such as the error's class; `None` when it worked.
    """

    profile: ResumeProfile | None
    contact: ResumeContact | None
    years: YearsResult
    call: CallInfo
    error_code: str | None


async def parse_resume(
    gateway: Gateway, text: str, *, today: dt.date, budget_class: BudgetClass
) -> ParseOutcome:
    """Parse a resume's text into a profile, and work out its total years.

    Args:
        gateway: The model gateway.
        text: The resume's extracted text.
        today: The clock's date: `present` in a role means its month.
        budget_class: Whose share of the daily limits the call uses.

    Returns:
        The profile, the contact details, the years and the call; an answer that does not fit
        the schema even after a repair is an outcome with its error code, not an exception.

    Raises:
        GatewayError: For any other failure, such as a replay without a recording.
    """
    request = LLMRequest(
        purpose=Purpose.PARSE,
        tier=Tier.FAST,
        prompt=PromptRef(
            id=PARSE_PROMPT,
            version=PARSE_PROMPT_VERSION,
            variables={"resume": mark_untrusted(text, DataKind.RESUME)},
        ),
        temperature=0,
        max_output_tokens=PARSE_MAX_OUTPUT_TOKENS,
        budget_class=budget_class,
    )
    try:
        answer = await gateway.structured(request, ResumeProfileDraft)
    except ModelOutputError as error:
        call = CallInfo(model=None, prompt_id=PARSE_PROMPT, prompt_version=PARSE_PROMPT_VERSION)
        years = compute_total_years([], today)
        return ParseOutcome(None, None, years, call, type(error).__name__)
    draft = answer.value
    profile = ResumeProfile.model_validate(draft.model_dump(exclude={"contact"}))
    return ParseOutcome(
        profile=profile,
        contact=draft.contact,
        years=compute_total_years(profile.experience, today),
        call=call_info(answer.response, PARSE_PROMPT, PARSE_PROMPT_VERSION),
        error_code=None,
    )


def call_info(response: LLMResponse, prompt_id: str, prompt_version: int) -> CallInfo:
    """Return what a stored row records of the call that answered.

    A call answered without a recording says who answered it all the same: the fake models
    or the live providers, so a page can mark what a test model made.
    """
    source = response.source
    if source is None:
        source = RecordSource.FAKE if response.provider == FAKE_PROVIDER else RecordSource.LIVE
    return CallInfo(
        model=response.model,
        prompt_id=prompt_id,
        prompt_version=prompt_version,
        request_sha256=response.request_sha256,
        source=source,
        cassette=response.cassette,
    )
