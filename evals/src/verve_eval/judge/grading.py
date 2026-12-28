"""Grading one answer with the judge: one structured call, one repair, never a guess.

`judge_answer` sends one answer to the `judge` tier (purpose `judge`, the caller's budget class, at
most 300 tokens back) and validates the reply as `JudgeVerdict`, with the gateway's one repair
request on a validation failure. A reply that still breaks the schema, names a sentence the answer
does not have, or calls an answer grounded while listing unsupported sentences, is `judge_failed`:
counted, never guessed. An answer a `qwen/` model wrote is skipped as `same_family`, without a
call: the judge never grades its own family. `judge_item` grades a judge item the same way.
"""

from dataclasses import dataclass
from typing import Final, Literal

from verve.ai.llm import Gateway
from verve.ai.llm.errors import StructuredOutputError
from verve.ai.llm.types import CallContext
from verve_eval.judge.prompt import Gradable, judge_request
from verve_eval.judge.schema import JudgeItem, JudgeVerdict

SAME_FAMILY_PREFIX: Final = "qwen/"
JudgeStatus = Literal["judged", "judge_failed", "same_family"]


@dataclass(frozen=True, slots=True)
class JudgeOutcome:
    """What the judge made of one item.

    Attributes:
        item_id: The item.
        status: Judged, failed (a reply that broke the schema or its rules), or skipped as the
            judge's own family.
        verdict: The verdict, when judged.
        model: The model that answered, when a call was made.
        source: Who answered the recording (`live` or `fake`), on a hit or a record.
        repaired: Whether the gateway's repair request was needed.
        failure: Why it failed: `judge_failed:<reason>`.
    """

    item_id: str
    status: JudgeStatus
    verdict: JudgeVerdict | None = None
    model: str | None = None
    source: str | None = None
    repaired: bool = False
    failure: str | None = None


async def judge_item(gateway: Gateway, item: JudgeItem, *, call: CallContext) -> JudgeOutcome:
    """Grade one item (see the module); a `qwen/` answer is skipped without a call."""
    return await judge_answer(gateway, item, item_id=item.id, model=item.source.model, call=call)


async def judge_answer(
    gateway: Gateway,
    answer: Gradable,
    *,
    item_id: str,
    model: str | None,
    call: CallContext,
) -> JudgeOutcome:
    """Grade one answer; one a `qwen/` model wrote is skipped without a call.

    Args:
        gateway: The run's gateway.
        answer: What the judge reads.
        item_id: The id its outcome carries.
        model: The model that wrote it, when known.
        call: Why and for whom the call is made.
    """
    if model is not None and model.startswith(SAME_FAMILY_PREFIX):
        return JudgeOutcome(item_id=item_id, status="same_family")
    try:
        reply = await gateway.structured(judge_request(answer, call=call), JudgeVerdict)
    except StructuredOutputError:
        return JudgeOutcome(item_id=item_id, status="judge_failed", failure="judge_failed:schema")
    response = reply.response
    source = response.source.value if response.source is not None else None
    problem = verdict_problem(reply.value, len(answer.answer_sentences))
    if problem is not None:
        return JudgeOutcome(
            item_id=item_id,
            status="judge_failed",
            model=response.model,
            source=source,
            repaired=reply.repaired,
            failure=f"judge_failed:{problem}",
        )
    verdict = reply.value.model_copy(update={"unsupported": sorted(set(reply.value.unsupported))})
    return JudgeOutcome(
        item_id=item_id,
        status="judged",
        verdict=verdict,
        model=response.model,
        source=source,
        repaired=reply.repaired,
    )


def verdict_problem(verdict: JudgeVerdict, sentences: int) -> str | None:
    """Return why a schema-valid verdict still cannot count, or `None` when it can."""
    if any(number < 1 or number > sentences for number in verdict.unsupported):
        return "sentence_out_of_range"
    if verdict.grounded and verdict.unsupported:
        return "grounded_with_unsupported"
    return None
