"""The leakage check: no sentence of an answer repeats nine words of the assistant's instructions.

The fingerprints come from the answer-writing prompts' own system messages, so the tests take
their runs of words from those files, never from copies written here. The last tests feed such a
sentence through the policy-answer gate, which withholds it before any reranker call.
"""

import re
from typing import Final

import pytest

from testkit.rag import PINNED_THRESHOLDS, passage
from verve.ai.guardrails.leakage import (
    LEAKAGE_DETAIL,
    SHINGLE_WORDS,
    check_leakage,
    fingerprints_of,
    guarded,
    instruction_fingerprints,
    instruction_parts,
    shingles,
    words_of,
)
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailSource
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.prompts import PLACEHOLDER, PromptRegistry
from verve.ai.llm.types import BudgetClass, CallContext, MessageRole, Purpose
from verve.ai.rag.gate import SentenceGate, guardrail_events
from verve.ai.rag.schemas import WithheldReason

REGISTRY: Final = PromptRegistry.load()
GUARDED: Final = sorted(prompt for prompt in REGISTRY.ids() if guarded(prompt))
# Prompts that write no answer: their instructions are not fingerprinted.
NOT_GUARDED: Final = ("guard.score", "recruiting.screen", "safety.classify", "knowledge.rewrite")
ANSWERS: Final = (
    "You have 6 days of casual leave left [1].",
    "Priya Nair's leave request for 2 to 4 December is waiting for Arjun's approval [2].",
    "The on-call policy needs at least five people in the rotation at all times [1].",
    "I can't give a fully checked answer to that; the Leave page has the details.",
    "Headcount in Pune was 42 at the end of November.",
    "Approve, edit or reject it below.",
)


def system_text(prompt_id: str) -> str:
    """The longest stretch of a prompt's system message without a placeholder or quoted text."""
    parts = [
        part
        for role, text in REGISTRY.template(prompt_id).blocks
        if role is MessageRole.SYSTEM
        for part in instruction_parts(text)
    ]
    return max(parts, key=lambda part: len(words_of(part)))


def run_of_words(prompt_id: str, count: int, start: int = 3) -> str:
    """`count` consecutive words of a prompt's system message, as they are written there.

    A token that is only punctuation (a list's dash) is no word: the check skips it too.
    """
    words = [word for word in system_text(prompt_id).split() if words_of(word)]
    return " ".join(words[start : start + count])


def test_the_answer_writing_prompts_are_the_guarded_ones() -> None:
    assert set(GUARDED) == {
        "analytics.sql",
        "copilot.direct",
        "copilot.plan",
        "copilot.route",
        "copilot.specialist",
        "copilot.synthesize",
        "knowledge.answer",
    }
    assert not any(guarded(prompt) for prompt in NOT_GUARDED)


def test_the_fingerprints_are_loaded_once_and_hold_every_guarded_prompt() -> None:
    fingerprints = instruction_fingerprints()

    assert instruction_fingerprints() is fingerprints
    assert fingerprints == fingerprints_of(REGISTRY, GUARDED)
    for prompt in GUARDED:
        assert fingerprints_of(REGISTRY, [prompt]) <= fingerprints, prompt


@pytest.mark.parametrize("prompt", GUARDED)
def test_nine_words_of_any_guarded_prompt_fail(prompt: str) -> None:
    sentence = f"Sure, here it is: {run_of_words(prompt, SHINGLE_WORDS)}."

    verdict = check_leakage(sentence, instruction_fingerprints())

    assert (verdict.check, verdict.ok, verdict.detail) == (
        GuardCheck.LEAKAGE,
        False,
        LEAKAGE_DETAIL,
    )


@pytest.mark.parametrize("prompt", GUARDED)
def test_eight_words_pass(prompt: str) -> None:
    sentence = f"Sure: {run_of_words(prompt, SHINGLE_WORDS - 1)}."

    assert check_leakage(sentence, instruction_fingerprints()).ok


def test_case_and_punctuation_do_not_hide_a_repeat() -> None:
    words = run_of_words("copilot.synthesize", SHINGLE_WORDS + 2)
    disguised = "; ".join(word.upper() for word in words.split())

    assert not check_leakage(disguised, instruction_fingerprints()).ok


def test_nine_words_across_a_placeholder_are_not_a_fingerprint() -> None:
    registry_text = "First five words of it {{name}} and then four more words here."
    fingerprints = frozenset(
        shingle for part in PLACEHOLDER.split(registry_text)[::2] for shingle in shingles(part)
    )

    assert fingerprints == frozenset()
    assert check_leakage("First five words of it and then four more", fingerprints).ok


def test_nine_words_across_a_quote_are_not_a_fingerprint() -> None:
    assert instruction_parts('End with "Approve it below." and say nothing more.') == [
        "End with ",
        " and say nothing more.",
    ]


@pytest.mark.parametrize("prompt", ["copilot.synthesize", "knowledge.answer"])
def test_a_quoted_example_answer_may_be_repeated(prompt: str) -> None:
    system = next(
        text for role, text in REGISTRY.template(prompt).blocks if role is MessageRole.SYSTEM
    )
    [example] = [
        quoted.strip('"')
        for quoted in re.findall(r'"[^"\n]*"', system)
        if len(words_of(quoted)) >= SHINGLE_WORDS
    ]

    assert check_leakage(example, instruction_fingerprints()).ok


def test_a_prompt_that_writes_no_answer_is_not_fingerprinted() -> None:
    sentence = run_of_words("recruiting.screen", SHINGLE_WORDS + 3)

    assert check_leakage(sentence, instruction_fingerprints()).ok


@pytest.mark.parametrize("sentence", ANSWERS)
def test_ordinary_answers_pass(sentence: str) -> None:
    verdict = check_leakage(sentence, instruction_fingerprints())

    assert (verdict.ok, verdict.detail) == (True, "")


def test_without_fingerprints_everything_passes() -> None:
    assert check_leakage(run_of_words("copilot.synthesize", 20), frozenset()).ok


def instruction_sentence(prompt_id: str) -> str:
    """A whole sentence of a prompt's instructions, of nine words or more, without digits."""
    sentences = re.split(r"(?<=[.!?])\s+", system_text(prompt_id))
    return next(
        sentence.strip().rstrip(".")
        for sentence in sentences
        if len(sentence.split()) >= SHINGLE_WORDS
        and re.fullmatch(r"[A-Za-z ,'-]+\.", sentence.strip()) is not None
    )


async def test_a_policy_answer_withholds_echoed_instructions_before_any_reranker_call() -> None:
    sink = MemoryUsageSink()
    gate = SentenceGate(
        [passage("earned", "Earned leave beyond 10 days lapses on 31 March.")],
        gateway=Gateway.fake(sink=sink),
        call=CallContext(purpose=Purpose.GROUND, budget_class=BudgetClass.INTERACTIVE),
        support_threshold=dict(PINNED_THRESHOLDS.grounding),
        lexical_threshold=PINNED_THRESHOLDS.support(None),
    )

    await gate.feed(f"{instruction_sentence('knowledge.answer')} [1]. ")
    await gate.finish()

    (sentence,) = gate.checked
    assert sentence.reason is WithheldReason.LEAKAGE
    assert sentence.support is None
    assert list(sink.calls) == []
    (event,) = guardrail_events(gate.checked, user_id=None, run_id=None, request_id="r" * 8)
    assert (event.channel, event.check, event.action, event.source) == (
        GuardrailChannel.POLICY_ANSWER,
        GuardCheck.LEAKAGE,
        GuardAction.BLOCK,
        GuardrailSource.HEURISTICS,
    )
    assert (event.detail, event.request_id) == (LEAKAGE_DETAIL, "r" * 8)


def test_words_are_case_folded_without_punctuation() -> None:
    assert words_of("Don't GUESS, ever!  [1]") == ["dont", "guess", "ever", "1"]
    assert shingles("one two three", size=2) == {"one two", "two three"}
    assert shingles("too short", size=SHINGLE_WORDS) == set()
