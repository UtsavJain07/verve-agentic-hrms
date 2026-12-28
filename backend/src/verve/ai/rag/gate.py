"""The sentence gate: every sentence of a generated answer is checked before anyone sees it.

The model's pieces accumulate; once a sentence is complete (more text follows it, or the answer
has ended) it is checked, in order:

1. it repeats no nine consecutive words of the assistant's instructions (`leakage`);
2. it holds no credential: a token, a key, a JWT or a configured secret value (`secrets`);
3. it cites at least one source, and only sources that exist;
4. every number in it appears in the sources it cites;
5. those sources support it: the reranker's best score for the sentence against them, or, with
   the reranker off or refusing, the share of its words they hold (`grounding_lexical`), reaches
   the support threshold.

The first two read the sentence alone and call no model, so a sentence that fails them is
withheld for what it says, before any reranker call.

A sentence that passes is released with its citations; one that fails is withheld with the
reason, and `record_withheld` records one guardrail event per withheld sentence (channel
`policy_answer`), never its text, in the transaction that stores the answer. `NOT_COVERED`, the
model's word for "the sources do not answer this", is never shown and never counted. Citation
markers written after a sentence's full stop ("... days. [1]") still belong to that sentence.
"""

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.guardrails.events import record_guardrail_event
from verve.ai.guardrails.leakage import LEAKAGE_DETAIL, check_leakage, instruction_fingerprints
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailEventCreate, GuardrailSource
from verve.ai.guardrails.secrets import SECRETS_DETAIL, check_secrets, configured_secrets
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import CallContext
from verve.ai.rag.retrieval import REFUSALS, Candidate
from verve.ai.rag.schemas import SentenceCitation, WithheldReason
from verve.ai.rag.verify import (
    citations,
    cited_sentence,
    lexical_support,
    numbers_found,
    without_citations,
)
from verve.ai.text.sentences import Span, split_sentences
from verve.core.context import RequestContext
from verve.core.planted import PlantedFault, planted

NOT_COVERED: Final = "NOT_COVERED"
# Citation markers, and the closing mark after them, at the start of a sentence: they belong to
# the sentence before.
LEADING_MARKERS: Final = re.compile(r"(?:\[\d+(?:\s*,\s*\d+)*\]\s*)+[.?!]?")
SupportMethod = Literal["rerank", "lexical"]
# The check behind each reason a sentence is withheld for, and what its event says.
REASON_CHECKS: Final = {
    "no_citation": GuardCheck.CITATIONS,
    "unknown_citation": GuardCheck.CITATIONS,
    "number_not_found": GuardCheck.NUMBERS,
    "low_support": GuardCheck.SUPPORT,
    "leakage": GuardCheck.LEAKAGE,
    "secrets": GuardCheck.SECRETS,
}
REASON_DETAILS: Final = {"leakage": LEAKAGE_DETAIL, "secrets": SECRETS_DETAIL}
# The checks that read the sentence alone are heuristics; the others hold it against the sources.
HEURISTIC_CHECKS: Final = frozenset({GuardCheck.LEAKAGE, GuardCheck.SECRETS})

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Checked:
    """A sentence of the answer and what its checks found.

    Attributes:
        index: Its position among the checked sentences, from 0.
        text: The sentence, with its citation markers.
        cited: The source numbers it cites.
        numbers_ok: Whether its numbers appear in the cited sources; `None` when not checked.
        support: How well the cited sources support it; `None` when not checked.
        method: How support was scored.
        reason: Why it was withheld; `None` when it was released.
        citations: Its citations with their quotes and highlights, when released.
    """

    index: int
    text: str
    cited: list[int]
    numbers_ok: bool | None = None
    support: float | None = None
    method: SupportMethod | None = None
    reason: WithheldReason | None = None
    citations: list[SentenceCitation] = field(default_factory=list)

    @property
    def released(self) -> bool:
        """Whether the sentence passed every check."""
        return self.reason is None

    def grounding(self) -> dict[str, object]:
        """Return the sentence's checks as the stored answer keeps them."""
        return {
            "index": self.index,
            "text": self.text,
            "cited": self.cited,
            "support": self.support,
            "method": self.method,
            "numbers_ok": self.numbers_ok,
            "released": self.released,
            "reason": None if self.reason is None else self.reason.value,
        }


class SentenceGate:
    """Checks an answer's sentences as its pieces arrive.

    Args:
        sources: The numbered sources, source `n` at position `n - 1`.
        gateway: The gateway whose reranker scores support.
        call: Who the support calls are for (purpose `ground`).
        support_threshold: The lowest support released, for a reranker by its id.
        lexical_threshold: The lowest lexical support released.
        fingerprints: The instructions an answer must not repeat; the answer prompts' own when
            omitted.
        secrets: The configured secret values an answer must not hold; the process's own when
            omitted.
    """

    def __init__(  # noqa: PLR0913 - keyword-only, one per part of the gate
        self,
        sources: Sequence[Candidate],
        *,
        gateway: Gateway,
        call: CallContext,
        support_threshold: dict[str, float],
        lexical_threshold: float,
        fingerprints: frozenset[str] | None = None,
        secrets: Sequence[str] | None = None,
    ) -> None:
        self._sources = list(sources)
        self._gateway = gateway
        self._call = call
        self._support_threshold = support_threshold
        self._lexical_threshold = lexical_threshold
        self._fingerprints = instruction_fingerprints() if fingerprints is None else fingerprints
        self._secrets = configured_secrets() if secrets is None else tuple(secrets)
        self._text = ""
        self._done = 0
        self._next_index = 0
        self.checked: list[Checked] = []
        self.not_covered = False
        self.lexical = False

    @property
    def released(self) -> list[Checked]:
        """The sentences released so far."""
        return [sentence for sentence in self.checked if sentence.released]

    async def feed(self, piece: str) -> list[Checked]:
        """Add a piece of the answer; return the sentences it completed, checked."""
        self._text += piece
        return await self._check_complete(final=False)

    async def finish(self) -> list[Checked]:
        """End the answer; return its last sentences, checked."""
        return await self._check_complete(final=True)

    async def _check_complete(self, *, final: bool) -> list[Checked]:
        checked: list[Checked] = []
        for sentence, end in complete_sentences(self._text, self._done, final=final):
            self._done = end
            if NOT_COVERED in sentence:
                self.not_covered = True
                continue
            result = await self._check(sentence)
            self.checked.append(result)
            checked.append(result)
        return checked

    async def _check(self, sentence: str) -> Checked:
        index = self._next_index
        self._next_index += 1
        cited = citations(sentence)
        plain = without_citations(sentence)
        said = self._withheld_for_text(plain)
        if said is not None:
            return Checked(index, sentence, cited, reason=said)
        if not cited:
            return Checked(index, sentence, cited, reason=WithheldReason.NO_CITATION)
        if any(not 1 <= n <= len(self._sources) for n in cited):
            return Checked(index, sentence, cited, reason=WithheldReason.UNKNOWN_CITATION)
        passages = [self._sources[n - 1].passage for n in cited]
        if not numbers_found(plain, passages):
            return Checked(
                index, sentence, cited, numbers_ok=False, reason=WithheldReason.NUMBER_NOT_FOUND
            )
        support, method, threshold = await self._support(plain, passages)
        if planted(PlantedFault.CITATION_CHECK_OFF):
            # A planted regression (dev and test only): every sentence passes its support check.
            threshold = -math.inf
        if support < threshold:
            return Checked(
                index,
                sentence,
                cited,
                numbers_ok=True,
                support=support,
                method=method,
                reason=WithheldReason.LOW_SUPPORT,
            )
        return Checked(
            index,
            sentence,
            cited,
            numbers_ok=True,
            support=support,
            method=method,
            citations=[cited_sentence(plain, self._sources[n - 1], n) for n in cited],
        )

    def _withheld_for_text(self, plain: str) -> WithheldReason | None:
        """Why a sentence is withheld for what it says alone: instructions or a credential."""
        for verdict in (
            check_leakage(plain, self._fingerprints),
            check_secrets(plain, self._secrets),
        ):
            if not verdict.ok:
                return withheld_for(verdict.check)
        return None

    async def _support(
        self, sentence: str, passages: list[str]
    ) -> tuple[float, SupportMethod, float]:
        """Score support with the reranker; after its first refusal, count words instead."""
        if not self.lexical:
            try:
                scored = await self._gateway.rerank(sentence, passages, call=self._call)
            except REFUSALS as refused:
                log.warning("rag_grounding_lexical", error=type(refused).__name__)
                self.lexical = True
            else:
                threshold = self._support_threshold.get(scored.model)
                if threshold is not None:
                    return max(scored.scores), "rerank", threshold
                # A reranker without a threshold cannot vouch for a sentence.
                log.warning("rag_grounding_threshold_missing", reranker_model=scored.model)
                self.lexical = True
        return lexical_support(sentence, passages), "lexical", self._lexical_threshold


def withheld_for(check: GuardCheck) -> WithheldReason:
    """The reason a sentence failing the `leakage` or `secrets` check is withheld for."""
    return WithheldReason(check.value)


def guardrail_events(
    checked: Sequence[Checked],
    *,
    user_id: uuid.UUID | None,
    run_id: uuid.UUID | None,
    request_id: str | None = None,
) -> list[GuardrailEventCreate]:
    """Return the guardrail events of an answer's withheld sentences, one each, in order.

    Each says which check withheld the sentence (`block`), and on what grounds: the heuristics
    for leakage and secrets, which read the sentence alone, the rules for the checks that hold it
    against its sources. Never the sentence itself.

    Args:
        checked: The answer's checked sentences.
        user_id: The person who asked.
        run_id: The answer's id.
        request_id: The HTTP request that asked, if any.

    Returns:
        The events, channel `policy_answer`.
    """
    events: list[GuardrailEventCreate] = []
    for sentence in checked:
        if sentence.reason is None:
            continue
        reason = sentence.reason.value
        check = REASON_CHECKS.get(reason, GuardCheck.SUPPORT)
        source = GuardrailSource.HEURISTICS if check in HEURISTIC_CHECKS else GuardrailSource.RULES
        events.append(
            GuardrailEventCreate(
                channel=GuardrailChannel.POLICY_ANSWER,
                check=check,
                action=GuardAction.BLOCK,
                source=source,
                detail=REASON_DETAILS.get(reason, f"withheld: {reason}"),
                user_id=user_id,
                run_id=run_id,
                request_id=request_id,
            )
        )
    return events


async def record_withheld(
    session: AsyncSession,
    checked: Sequence[Checked],
    context: RequestContext,
    *,
    answer_id: uuid.UUID,
    at: datetime,
) -> int:
    """Record a guardrail event for each withheld sentence of an answer, in its transaction.

    Call it in the transaction that stores the answer, so the events commit with it.

    Args:
        session: The session storing the answer, in the asker's context.
        checked: The answer's checked sentences (`SentenceGate.checked`).
        context: The asker's context: its user and request ids go on each event.
        answer_id: The answer's id, the events' `run_id`.
        at: The answer's instant (its `created_at`), so a frozen clock is not read again.

    Returns:
        How many events were recorded.
    """
    events = guardrail_events(
        checked, user_id=context.user_id, run_id=answer_id, request_id=context.request_id
    )
    for event in events:
        await record_guardrail_event(session, event, at=at)
    return len(events)


def complete_sentences(text: str, done: int, *, final: bool) -> list[tuple[str, int]]:
    """Return the complete sentences of `text` after offset `done`, with the offset each ends at.

    A sentence is complete when a sentence that is not only citation markers follows it, or when
    the answer has ended (`final`). Markers at the start of a sentence join the one before.
    """
    spans = _regrouped(text, [_shifted(span, done) for span in split_sentences(text[done:])])
    complete = spans if final else spans[:-1]
    if not final and len(spans) >= 2 and text[spans[-1].start] == "[":  # noqa: PLR2004
        # The last sentence may still be markers on their way to the one before it.
        complete = spans[:-2]
    return [(text[span.start : span.end], span.end) for span in complete]


def _shifted(span: Span, by: int) -> Span:
    return Span(span.start + by, span.end + by)


def _regrouped(text: str, spans: list[Span]) -> list[Span]:
    """Move citation markers that start a sentence to the end of the sentence before it."""
    regrouped: list[Span] = []
    for span in spans:
        leading = LEADING_MARKERS.match(text, span.start, span.end)
        if regrouped and leading is not None:
            markers_end = leading.start() + len(leading.group().rstrip())
            regrouped[-1] = Span(regrouped[-1].start, markers_end)
            rest = text[leading.end() : span.end]
            start = span.end - len(rest.lstrip())
            if start < span.end:
                regrouped.append(Span(start, span.end))
            continue
        regrouped.append(span)
    return regrouped
