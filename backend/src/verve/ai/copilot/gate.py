"""The answer gate: every sentence of an answer is checked before anyone sees it.

The gate reads the streamed answer, cuts it into sentences (`ai.rag.gate.complete_sentences`, so
markers after a full stop stay with their sentence) and runs the checks on each: numbers,
citations, scope, and support for a sentence citing a passage (the reranker through the gateway,
or the share of its words when the reranker is off, as v0.6's grounding does), then leakage (no
nine words of the assistant's instructions) and secrets (no credential). A passing sentence
is released at once as `answer.delta`. The first failure stops the release, appends
`guard.flagged {action: regenerate}` and asks the model once more, with the released sentences and
the failure as feedback, continuing after them; a second failure, or a model that cannot answer,
ends the answer with the fallback sentence and `guard.flagged {action: fallback}`. Released
sentences stay released. The cancel flag is read between sentences. The feedback never carries a
credential: the withheld sentence goes back to the model with any credential masked.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import ReleasedSentence, SourceKind, SourceRef
from verve.ai.guardrails.citations import check_citations
from verve.ai.guardrails.leakage import check_leakage, instruction_fingerprints
from verve.ai.guardrails.provenance import NumberPool, check_numbers
from verve.ai.guardrails.scope import DirectoryIndex, VisibleSet, check_scope
from verve.ai.guardrails.secrets import check_secrets, configured_secrets, mask_secrets
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck, Verdict
from verve.ai.llm.errors import BudgetExceeded, GatewayError
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import CallContext, LLMRequest, StreamEnd
from verve.ai.rag.abstain import LEXICAL
from verve.ai.rag.gate import complete_sentences
from verve.ai.rag.retrieval import REFUSALS
from verve.ai.rag.verify import citations, lexical_support, without_citations

FALLBACK_TEMPLATE: Final = "I can't give a fully checked answer to that; {page} has the details."
# At most one regeneration per run.
MAX_REGENERATIONS: Final = 1
WITHHELD_PREFIX: Final = "withheld: "
DETAIL_MAX: Final = 300

# Builds the answer's request: the sentences already released, and the feedback on the withheld
# one (empty for the first attempt).
type RequestFor = Callable[[Sequence[str], str], LLMRequest]


class SentenceChecker(Protocol):
    """Runs the checks on one sentence of the answer."""

    async def check(self, sentence: str, index: int) -> list[Verdict]:
        """Return every check's verdict on the sentence; it is released when all are ok."""


@dataclass(slots=True)
class RunChecker:
    """The run's checks: numbers, citations, scope, support, leakage and secrets.

    Attributes:
        sources: The run's numbered sources.
        pool: The numbers the answer may state.
        index: The directory, to find the people a sentence names.
        visible: The people the answer may name.
        gateway: The gateway whose reranker scores support.
        call: Who the support calls are for.
        thresholds: The lowest support released, by reranker, and `lexical` for the word count.
        lexical: Whether support is counted in words, after the reranker refused.
        fingerprints: The instructions an answer must not repeat; the answer prompts' own.
        secrets: The configured secret values an answer must not hold; the process's own.
    """

    sources: Sequence[SourceRef]
    pool: NumberPool
    index: DirectoryIndex
    visible: VisibleSet
    gateway: Gateway
    call: CallContext
    thresholds: Mapping[str, float]
    lexical: bool = False
    fingerprints: frozenset[str] = field(default_factory=instruction_fingerprints)
    secrets: Sequence[str] = field(default_factory=configured_secrets)
    _numbers: frozenset[int] = field(init=False)

    def __post_init__(self) -> None:
        self._numbers = frozenset(source.n for source in self.sources)

    async def check(self, sentence: str, index: int) -> list[Verdict]:
        """Run the checks on one sentence."""
        verdicts = [
            check_numbers(sentence, self.pool),
            check_citations(sentence, self._numbers, self.index),
            check_scope(sentence, self.index, self.visible),
        ]
        passages = [
            source.text
            for source in self.sources
            if source.kind is SourceKind.PASSAGE and source.n in citations(sentence)
        ]
        if passages:
            verdicts.append(await self._support(without_citations(sentence), passages))
        verdicts.append(check_leakage(sentence, self.fingerprints))
        verdicts.append(check_secrets(sentence, self.secrets))
        return [verdict.model_copy(update={"sentence": index}) for verdict in verdicts]

    async def _support(self, sentence: str, passages: list[str]) -> Verdict:
        """Score support with the reranker; after its first refusal, count words instead."""
        score, threshold = None, self.thresholds[LEXICAL]
        if not self.lexical:
            try:
                scored = await self.gateway.rerank(sentence, passages, call=self.call)
            except REFUSALS:
                self.lexical = True
            else:
                model_threshold = self.thresholds.get(scored.model)
                if model_threshold is None:
                    # A reranker without a threshold cannot vouch for a sentence.
                    self.lexical = True
                else:
                    score, threshold = max(scored.scores), model_threshold
        if score is None:
            score = lexical_support(sentence, passages)
        ok = score >= threshold
        detail = "" if ok else f"support {score:.2f} below {threshold:.2f}"
        return Verdict(check=GuardCheck.SUPPORT, ok=ok, detail=detail)


@dataclass(slots=True)
class GateResult:
    """What the gate released and found.

    Attributes:
        released: The released sentences, in order.
        verdicts: Every verdict, failed ones included.
        regenerated: Whether the answer was asked for again.
        fell_back: Whether it ended with the fallback sentence.
        cancelled: Whether the asker cancelled while it was being written.
    """

    released: list[ReleasedSentence] = field(default_factory=list)
    verdicts: list[Verdict] = field(default_factory=list)
    regenerated: bool = False
    fell_back: bool = False
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class _Failure:
    sentence: str
    verdict: Verdict


class AnswerGate:
    """Streams one answer through the checks, releasing each sentence that passes.

    Args:
        run: The run, whose gateway answers and whose events carry the released sentences.
        record: The step's record, which every model call is added to.
        checker: The checks.
        start: The index of the first sentence released (after those released before).
        page: The page the fallback sentence names, such as "the Leave page".
        sensitive: The source numbers holding pay data: a sentence citing one is sensitive.
        may_regenerate: Whether the run still has its one regeneration.
    """

    def __init__(  # noqa: PLR0913 - keyword-only, one per part of the gate
        self,
        run: RunHandle,
        record: StepRecord,
        checker: SentenceChecker,
        *,
        start: int,
        page: str,
        sensitive: frozenset[int] = frozenset(),
        may_regenerate: bool = True,
    ) -> None:
        self._run = run
        self._record = record
        self._checker = checker
        self._page = page
        self._sensitive = sensitive
        self._may_regenerate = may_regenerate
        self._next = start
        self.result = GateResult()

    async def answer(self, request_for: RequestFor) -> GateResult:
        """Write the answer: one attempt, one regeneration after a failure, then the fallback."""
        failure = await self._attempt(request_for((), ""), first=True)
        if failure is None or self.result.cancelled:
            return self.result
        if self._may_regenerate and isinstance(failure, _Failure):
            await self._flag(failure.verdict, GuardAction.REGENERATE)
            self.result.regenerated = True
            released = [sentence.text for sentence in self.result.released]
            failure = await self._attempt(request_for(released, feedback(failure)), first=False)
            if failure is None or self.result.cancelled:
                return self.result
        detail = failure.verdict if isinstance(failure, _Failure) else failure
        await self._flag(detail, GuardAction.FALLBACK)
        await self.release(fallback_sentence(self._page), [])
        self.result.fell_back = True
        return self.result

    async def release(self, text: str, cited: Sequence[int]) -> ReleasedSentence:
        """Release one sentence as `answer.delta`."""
        sentence = ReleasedSentence(index=self._next, text=text, citations=list(cited))
        self._next += 1
        self.result.released.append(sentence)
        await self._run.emit(
            RunEventType.ANSWER_DELTA,
            {"index": sentence.index, "text": sentence.text, "citations": sentence.citations},
            sensitive=bool(self._sensitive & set(cited)),
        )
        return sentence

    async def _attempt(self, request: LLMRequest, *, first: bool) -> _Failure | Verdict | None:
        """Stream one answer, releasing its sentences until one fails.

        Returns:
            The first failure, a verdict when the model could not answer, or `None`.

        Raises:
            BudgetExceeded: When the first attempt does not fit the run's budget: nothing was
                written, and the caller answers from a template instead.
        """
        text, done, failure = "", 0, None
        try:
            async for piece in self._run.gateway.stream(request):
                if isinstance(piece, StreamEnd):
                    self._record.add_call(request, piece.response)
                    continue
                if failure is not None or self.result.cancelled:
                    # Read to the end so the call is recorded; nothing more is released.
                    continue
                text += piece.text
                failure, done = await self._release_complete(text, done, final=False)
        except BudgetExceeded:
            if first and not self.result.released:
                raise
            return Verdict(check=GuardCheck.SUPPORT, ok=False, detail="the run's budget ran out")
        except GatewayError as error:
            return Verdict(check=GuardCheck.SUPPORT, ok=False, detail=_unavailable(error))
        if failure is None and not self.result.cancelled:
            failure, done = await self._release_complete(text, done, final=True)
        return failure

    async def _release_complete(
        self, text: str, done: int, *, final: bool
    ) -> tuple[_Failure | None, int]:
        for sentence, end in complete_sentences(text, done, final=final):
            done = end
            if self._run.cancel_requested():
                self.result.cancelled = True
                return None, done
            plain = sentence.strip()
            if not plain:
                continue
            verdicts = await self._checker.check(plain, self._next)
            self.result.verdicts.extend(verdicts)
            failed = next((verdict for verdict in verdicts if not verdict.ok), None)
            if failed is not None:
                return _Failure(plain, failed), done
            await self.release(plain, citations(plain))
        return None, done

    async def _flag(self, verdict: Verdict, action: GuardAction) -> None:
        await self._run.emit(
            RunEventType.GUARD_FLAGGED,
            {"check": verdict.check, "action": action, "detail": verdict.detail[:DETAIL_MAX]},
        )


def feedback(failure: _Failure) -> str:
    """Return the feedback block of a regeneration: the withheld sentence and why.

    Any credential in the sentence is masked first, whichever check failed: the feedback goes
    to the model, and into a recording when one is made. A sentence without one is unchanged.
    """
    sentence = mask_secrets(failure.sentence, configured_secrets())
    return (
        f"{WITHHELD_PREFIX}{sentence}\n"
        f"why: the {failure.verdict.check} check failed: {failure.verdict.detail}"
    )


def fallback_sentence(page: str) -> str:
    """Return the sentence an answer ends with when it cannot be checked, naming a page."""
    return FALLBACK_TEMPLATE.format(page=page)


def _unavailable(error: GatewayError) -> str:
    return f"the model could not answer ({type(error).__name__})"
