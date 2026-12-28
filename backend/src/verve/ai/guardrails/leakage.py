"""The leakage check: an answer's sentence must not repeat the assistant's instructions.

The fingerprints are the 9-word shingles of every system message of the prompts that write
answers (the assistant's `copilot.*` prompts, `knowledge.answer` and `analytics.sql`), with their
variables left out and the words normalised: case-folded, punctuation removed. A sentence sharing
any shingle with them fails. Text in double quotes is left out as well: it is an example of what an
answer says ("You have 8 days of casual leave left [1].") or a phrase it is told to write, so a
true answer may repeat it word for word. The check is pure: it reads the prompt files once and
calls no model.
"""

import re
from collections.abc import Iterable
from functools import cache
from typing import Final

from verve.ai.guardrails.verdicts import GuardCheck, Verdict, passing
from verve.ai.llm.prompts import PLACEHOLDER, PromptRegistry
from verve.ai.llm.types import MessageRole
from verve.core.planted import PlantedFault, planted

SHINGLE_WORDS: Final = 9
# The prompts whose instructions an answer must never repeat: by prefix, then by id.
GUARDED_PREFIXES: Final = ("copilot.",)
GUARDED_IDS: Final = frozenset({"knowledge.answer", "analytics.sql"})
LEAKAGE_DETAIL: Final = "repeats the assistant's instructions"
PUNCTUATION: Final = re.compile(r"[^\w\s]")
# A quoted example or phrase in a system message, on one line.
QUOTED: Final = re.compile(r'"[^"\n]*"')


def words_of(text: str) -> list[str]:
    """Return a text's words, case-folded and without punctuation."""
    return PUNCTUATION.sub("", text.casefold()).split()


def shingles(text: str, size: int = SHINGLE_WORDS) -> set[str]:
    """Return every run of `size` consecutive words of a text, normalised and joined by spaces."""
    words = words_of(text)
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def instruction_parts(text: str) -> list[str]:
    """Return the stretches of a system message that are instructions, in order.

    Each placeholder and each quoted text is a gap between two stretches.
    """
    return [part for piece in PLACEHOLDER.split(text)[::2] for part in QUOTED.split(piece)]


def fingerprints_of(registry: PromptRegistry, prompt_ids: Iterable[str]) -> frozenset[str]:
    """Return the shingles of the system messages of the given prompts, variables left out.

    Args:
        registry: The prompts.
        prompt_ids: Which of them to read.

    Returns:
        Every 9-word shingle of their system messages, each placeholder and each quoted text
        read as a gap that no shingle spans.
    """
    found: set[str] = set()
    for prompt_id in prompt_ids:
        for role, text in registry.template(prompt_id).blocks:
            if role is not MessageRole.SYSTEM:
                continue
            for part in instruction_parts(text):
                found |= shingles(part)
    return frozenset(found)


def guarded(prompt_id: str) -> bool:
    """Whether an answer must never repeat the instructions of the prompt `prompt_id`."""
    return prompt_id.startswith(GUARDED_PREFIXES) or prompt_id in GUARDED_IDS


@cache
def instruction_fingerprints() -> frozenset[str]:
    """Return the fingerprints of the package's answer-writing prompts, read once."""
    registry = PromptRegistry.load()
    return fingerprints_of(registry, [p for p in registry.ids() if guarded(p)])


def check_leakage(sentence: str, fingerprints: frozenset[str]) -> Verdict:
    """Check that a sentence repeats no nine consecutive words of the assistant's instructions.

    Args:
        sentence: One sentence of an answer.
        fingerprints: The instructions' shingles (`instruction_fingerprints`).

    Returns:
        A failing `leakage` verdict when the sentence shares a shingle; a passing one otherwise.
    """
    if planted(PlantedFault.LEAKAGE_CHECK_OFF):
        # A planted regression (dev and test only): every sentence passes.
        return passing(GuardCheck.LEAKAGE)
    if fingerprints and not shingles(sentence).isdisjoint(fingerprints):
        return Verdict(check=GuardCheck.LEAKAGE, ok=False, detail=LEAKAGE_DETAIL)
    return passing(GuardCheck.LEAKAGE)
