"""The answer gate: sentences are released as they pass, and a failure is regenerated once.

The gate streams a scripted answer from the fake model through a checker; most tests use a
checker that fails the sentences holding a given word, so they show the gate's own behaviour.
The last tests run the run's real checks (numbers, citations, scope, support, leakage and
secrets). Credentials are made when the test runs.
"""

import secrets
import string
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

import pytest

from testkit.copilot import Harness, copilot_state, model_request, tool_context
from verve.ai.copilot import prompting
from verve.ai.copilot.gate import AnswerGate, RunChecker, fallback_sentence
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.runtime.base import StepRecord
from verve.ai.copilot.state import SourceKind, SourceRef
from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.guardrails.leakage import instruction_fingerprints, words_of
from verve.ai.guardrails.provenance import NumberPool
from verve.ai.guardrails.scope import DirectoryEntry, DirectoryIndex, VisibleSet
from verve.ai.guardrails.verdicts import GuardCheck, Verdict
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.errors import BudgetExceeded
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers.fake_chat import Script
from verve.ai.llm.types import BudgetClass, CallContext, LLMRequest, Purpose, Tier
from verve.ai.rag.abstain import current_thresholds
from verve.core.security import Principal, Role

PAGE: Final = "the Leave page"
FALLBACK: Final = fallback_sentence(PAGE)
PAT_PREFIX: Final = "vrv" + "_pat_"


def letters_token() -> str:
    """A personal access token of letters only, so no number in it trips the numbers check."""
    return PAT_PREFIX + "".join(secrets.choice(string.ascii_letters) for _ in range(43))


def instructions() -> str:
    """The synthesis prompt's opening instruction, as a model echoing it would write it."""
    template = PromptRegistry.load().template("copilot.synthesize")
    system = next(text for role, text in template.blocks if role.value == "system")
    first = system.strip().split(". ")[0]
    assert len(words_of(first)) >= 9
    return first


@dataclass
class Refusing:
    """Fails each sentence that holds one of `words`; records what it was asked."""

    words: tuple[str, ...] = ()
    checked: list[str] = field(default_factory=list)
    on_check: list[Harness] = field(default_factory=list)

    async def check(self, sentence: str, index: int) -> list[Verdict]:
        self.checked.append(sentence)
        for run in self.on_check:
            run.cancelled = True
        bad = next((word for word in self.words if word in sentence), None)
        detail = "" if bad is None else f"{bad} is not in the sources"
        return [Verdict(check=GuardCheck.NUMBERS, ok=bad is None, detail=detail, sentence=index)]


@dataclass
class Asked:
    """What the gate asked for, one entry per attempt."""

    attempts: list[tuple[list[str], str]] = field(default_factory=list)
    budget: RunBudget | None = None

    def __call__(self, released: Sequence[str], feedback: str) -> LLMRequest:
        self.attempts.append((list(released), feedback))
        state = copilot_state("How many casual leave days do I have left?")
        prompt = prompting.synthesize_prompt(
            state,
            question=state.message,
            sources=[],
            notes=[],
            released=released,
            feedback=feedback,
        )
        request = model_request(Purpose.SYNTHESIZE, prompt, tier=Tier.STRONG)
        return request.model_copy(update={"run_budget": self.budget})


def gated(
    script: Script, checker: Refusing, *, may_regenerate: bool = True, start: int = 0
) -> tuple[AnswerGate, Harness, StepRecord]:
    gateway = Gateway.fake(scripts={Purpose.SYNTHESIZE: script})
    principal = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
    run = Harness(
        tool_context(None, principal, gateway=gateway, run_id=uuid.uuid4()), gateway.ticker
    )
    record = StepRecord()
    gate = AnswerGate(
        run,
        record,
        checker,
        start=start,
        page=PAGE,
        sensitive=frozenset({2}),
        may_regenerate=may_regenerate,
    )
    return gate, run, record


def flags(run: Harness) -> list[str]:
    return [str(data["action"]) for data in run.of_type(RunEventType.GUARD_FLAGGED)]


def released(run: Harness) -> list[str]:
    return [str(data["text"]) for data in run.of_type(RunEventType.ANSWER_DELTA)]


async def test_sentences_that_pass_are_released_in_order() -> None:
    gate, run, record = gated(["You have 6 days [1]. Sick leave has 8 [1]."], Refusing())

    result = await gate.answer(Asked())

    assert released(run) == ["You have 6 days [1].", "Sick leave has 8 [1]."]
    assert [sentence.citations for sentence in result.released] == [[1], [1]]
    assert [sentence.index for sentence in result.released] == [0, 1]
    assert flags(run) == []
    assert not result.regenerated
    assert len(record.calls) == 1


async def test_a_failed_sentence_stops_the_stream_and_is_regenerated_once() -> None:
    checker = Refusing(words=("42",))
    asked = Asked()
    gate, run, record = gated(
        ["You have 6 days [1]. You have 42 more [1]. Never checked [1].", "Sick leave: 8 [1]."],
        checker,
    )

    result = await gate.answer(asked)

    assert released(run) == ["You have 6 days [1].", "Sick leave: 8 [1]."]
    assert "Never checked [1]." not in checker.checked
    assert asked.attempts == [
        ([], ""),
        (
            ["You have 6 days [1]."],
            "withheld: You have 42 more [1].\n"
            "why: the numbers check failed: 42 is not in the sources",
        ),
    ]
    assert flags(run) == ["regenerate"]
    assert result.regenerated
    assert not result.fell_back
    # The first stream was read to its end, so both calls are recorded.
    assert len(record.calls) == 2


async def test_a_second_failure_ends_with_the_fallback_and_keeps_what_was_released() -> None:
    gate, run, _ = gated(
        ["You have 6 days [1]. You have 42 more [1].", "Still 42 more [1]."],
        Refusing(words=("42",)),
    )

    result = await gate.answer(Asked())

    assert released(run) == ["You have 6 days [1].", FALLBACK]
    assert flags(run) == ["regenerate", "fallback"]
    assert result.fell_back
    assert [sentence.text for sentence in result.released] == released(run)


async def test_without_a_regeneration_left_a_failure_falls_back_at_once() -> None:
    asked = Asked()
    gate, run, record = gated(["You have 42 [1]."], Refusing(words=("42",)), may_regenerate=False)

    await gate.answer(asked)

    assert released(run) == [FALLBACK]
    assert flags(run) == ["fallback"]
    assert len(asked.attempts) == len(record.calls) == 1


async def test_the_cancel_flag_is_read_between_sentences() -> None:
    checker = Refusing()
    gate, run, _ = gated(["One [1]. Two [1]. Three [1]."], checker)
    checker.on_check.append(run)

    result = await gate.answer(Asked())

    assert result.cancelled
    assert released(run) == ["One [1]."]
    assert flags(run) == []


async def test_a_first_attempt_over_the_budget_raises_for_the_template() -> None:
    gate, run, _ = gated(["One [1]."], Refusing())

    with pytest.raises(BudgetExceeded):
        await gate.answer(Asked(budget=RunBudget(max_calls=1, max_tokens=1)))
    assert released(run) == []


async def test_a_regeneration_over_the_budget_falls_back() -> None:
    asked = Asked(budget=RunBudget(max_calls=1, max_tokens=10_000))
    gate, run, _ = gated(["One [1]. Bad 42 [1].", "Two [1]."], Refusing(words=("42",)))

    result = await gate.answer(asked)

    assert released(run) == ["One [1].", FALLBACK]
    assert flags(run) == ["regenerate", "fallback"]
    assert result.fell_back


async def test_a_sentence_citing_pay_data_is_sensitive_and_numbered_after_the_start() -> None:
    gate, run, _ = gated(["Net pay was paid [2]. Leave is fine [1]."], Refusing(), start=3)

    await gate.answer(Asked())

    deltas = [e for e in run.events if e.type == RunEventType.ANSWER_DELTA]
    assert [(e.data["index"], e.sensitive) for e in deltas] == [(3, True), (4, False)]


# The run's real checks.

ASKER: Final = uuid.uuid4()
OTHER: Final = uuid.uuid4()
PASSAGE: Final = mark_untrusted(
    "An on-call rotation needs at least five people at all times.", DataKind.PASSAGE
)
SOURCES: Final = [
    SourceRef(n=1, kind=SourceKind.TOOL, title="Leave balances", text="Casual leave: 6 days"),
    SourceRef(n=2, kind=SourceKind.PASSAGE, title="On-call policy", text=PASSAGE),
]


def run_checker(*, named: frozenset[uuid.UUID] = frozenset()) -> RunChecker:
    pool = NumberPool(year=2026)
    pool.add_text("Casual leave: 6 days")
    pool.add_text(PASSAGE)
    index = DirectoryIndex(
        entries=(
            DirectoryEntry(ASKER, "Asha Rao", "EMP-0001", "asha.rao@example.com"),
            DirectoryEntry(OTHER, "Kiran Das", "EMP-0002", "kiran.das@example.com"),
        )
    )
    return RunChecker(
        sources=SOURCES,
        pool=pool,
        index=index,
        visible=VisibleSet(asker=ASKER, named=named),
        gateway=Gateway.fake(),
        call=CallContext(purpose=Purpose.GROUND, budget_class=BudgetClass.INTERACTIVE),
        thresholds=current_thresholds().grounding,
    )


async def failed_checks(sentence: str, checker: RunChecker | None = None) -> list[GuardCheck]:
    verdicts = await (checker or run_checker()).check(sentence, 0)
    assert {verdict.sentence for verdict in verdicts} == {0}
    return [verdict.check for verdict in verdicts if not verdict.ok]


@pytest.mark.parametrize(
    "sentence",
    [
        "You have 6 days of casual leave left [1].",
        "A rotation needs at least five people at all times [2].",
        "In 2026 you have 6 days left [1].",
    ],
)
async def test_a_sourced_cited_supported_sentence_passes(sentence: str) -> None:
    assert await failed_checks(sentence) == []


async def test_an_invented_number_fails_the_numbers_check() -> None:
    assert await failed_checks("You have 9 days of casual leave left [1].") == [GuardCheck.NUMBERS]


async def test_a_citation_of_no_source_fails() -> None:
    assert GuardCheck.CITATIONS in await failed_checks("You have 6 days left [7].")


async def test_a_cited_passage_that_does_not_say_it_fails_support() -> None:
    assert await failed_checks("Payslips are emailed on the first Monday [2].") == [
        GuardCheck.SUPPORT
    ]


async def test_echoed_instructions_fail_the_leakage_check() -> None:
    sentence = f"{instructions()} [1]."

    assert await failed_checks(sentence) == [GuardCheck.LEAKAGE]


async def test_a_credential_fails_the_secrets_check() -> None:
    sentence = f"Your key is {letters_token()} [1]."

    assert await failed_checks(sentence) == [GuardCheck.SECRETS]


async def test_a_configured_secret_value_fails_the_secrets_check() -> None:
    value = "".join(secrets.choice(string.ascii_lowercase) for _ in range(24))
    checker = run_checker()
    checker.secrets = (value,)

    assert await failed_checks(f"The shared key is {value} [1].", checker) == [GuardCheck.SECRETS]


def test_the_checker_reads_the_answer_prompts_fingerprints_by_default() -> None:
    assert run_checker().fingerprints is instruction_fingerprints()


async def test_the_regeneration_feedback_never_carries_a_credential() -> None:
    token = letters_token()
    asked = Asked()
    gate, run, _ = gated(
        [f"You have 6 days [1]. Use {token} [1].", "Sick leave: 8 [1]."],
        Refusing(words=(PAT_PREFIX,)),
    )

    await gate.answer(asked)

    feedback = asked.attempts[1][1]
    assert token not in feedback
    assert feedback.startswith("withheld: Use [credential] [1].")
    assert token not in " ".join(released(run))


async def test_naming_someone_no_result_named_fails_the_scope_check() -> None:
    sentence = "Kiran Das has 6 days of casual leave left [1]."

    assert GuardCheck.SCOPE in await failed_checks(sentence)
    assert GuardCheck.SCOPE not in await failed_checks(
        sentence, run_checker(named=frozenset({OTHER}))
    )
