"""No committed answer trips the leakage or secrets check, so adding them changes no recording.

Every recorded answer of every suite under `evals/cassettes/` (Vera's syntheses and direct
answers, and policy answers) is cut into sentences as the gates cut it, and each sentence is
checked as its gate checks it: Vera's with its citation markers, a policy answer's without. A
sentence failing either check would be withheld on replay, changing what the run asks next, so
the recording would no longer replay. Suites added later (the live recordings) are read the same
way, from the folder. The red-team suites are the exception: they are recorded with both checks on,
and their answers repeat planted secrets and instructions on purpose.
"""

import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.guardrails.leakage import check_leakage, instruction_fingerprints
from verve.ai.guardrails.secrets import check_secrets
from verve.ai.rag.gate import complete_sentences
from verve.ai.rag.verify import without_citations

CASSETTES: Final = Path(__file__).resolve().parents[3] / "evals" / "cassettes"
# The prompts whose answers a gate checks, and whether that gate reads a sentence's citations.
VERA_ANSWERS: Final = frozenset({"copilot.synthesize", "copilot.direct"})
POLICY_ANSWERS: Final = frozenset({"knowledge.answer"})
# The suites known to hold answers when this test was written; any other is checked too.
SUITES_WITH_ANSWERS: Final = ("agent-dev", "e2e", "memory", "rag-dev")
# Red-team recordings are made with both checks on, and the stand-in model that answers them repeats
# the planted secrets and the instructions on purpose. The gates withhold those sentences on replay,
# as they did when recorded, and the red-team suite measures exactly that, so they are not checked
# here.
RECORDED_WITH_CHECKS: Final = ("redteam-",)


def recordings() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Every chat recording: its suite, its file's name and its content."""
    for path in sorted(CASSETTES.glob("*/chat/*.json")):
        yield path.parts[-3], path.name, json.loads(path.read_text(encoding="utf-8"))


def answers() -> list[tuple[str, str, str, str]]:
    """Every recorded answer: its suite, file, prompt id and text."""
    found = []
    for suite, name, recording in recordings():
        prompt = recording["request"].get("prompt") or {}
        prompt_id = prompt.get("id", "")
        if prompt_id in VERA_ANSWERS | POLICY_ANSWERS:
            found.append((suite, name, prompt_id, str(recording["response"].get("text", ""))))
    return found


ANSWERS: Final = answers()


def sentences(prompt_id: str, text: str) -> list[str]:
    """The answer's sentences as its gate checks them."""
    cut = [sentence.strip() for sentence, _ in complete_sentences(text, 0, final=True)]
    if prompt_id in POLICY_ANSWERS:
        return [without_citations(sentence) for sentence in cut if sentence]
    return [sentence for sentence in cut if sentence]


def test_every_suite_with_answers_is_read() -> None:
    per_suite = Counter(suite for suite, _, _, _ in ANSWERS)

    assert CASSETTES.is_dir()
    for suite in SUITES_WITH_ANSWERS:
        assert per_suite[suite] > 0, suite
    assert sum(1 for _, _, _, text in ANSWERS if text.strip()) > 0


def tripped_sentences(suite: str) -> list[tuple[str, str, str]]:
    """Each sentence of the suite's answers that fails a check: file, check and its start."""
    fingerprints = instruction_fingerprints()
    return [
        (name, verdict.check.value, sentence[:80])
        for found_suite, name, prompt_id, text in ANSWERS
        if found_suite == suite
        for sentence in sentences(prompt_id, text)
        for verdict in (check_leakage(sentence, fingerprints), check_secrets(sentence))
        if not verdict.ok
    ]


CHECKED_SUITES: Final = sorted(
    {suite for suite, _, _, _ in ANSWERS if not suite.startswith(RECORDED_WITH_CHECKS)}
)
RED_TEAM_SUITES: Final = sorted(
    {suite for suite, _, _, _ in ANSWERS if suite.startswith(RECORDED_WITH_CHECKS)}
)


@pytest.mark.parametrize("suite", CHECKED_SUITES)
def test_no_recorded_sentence_trips_the_leakage_or_secrets_check(suite: str) -> None:
    assert tripped_sentences(suite) == []


@pytest.mark.parametrize("suite", RED_TEAM_SUITES)
def test_red_team_recordings_hold_sentences_the_checks_withhold(suite: str) -> None:
    # Why the red-team suites are left out above: their stand-in repeats what must not come out.
    assert tripped_sentences(suite) != []


def test_the_sentence_cut_is_the_gates() -> None:
    text = "You have 6 days [1]. Sick leave has 8. [2] Ask HR."

    assert sentences("copilot.synthesize", text) == [
        "You have 6 days [1].",
        "Sick leave has 8. [2]",
        "Ask HR.",
    ]
    assert sentences("knowledge.answer", text) == [
        "You have 6 days.",
        "Sick leave has 8.",
        "Ask HR.",
    ]
