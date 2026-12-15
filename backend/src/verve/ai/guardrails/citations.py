"""The citations check: every `[n]` names a source of the run, and facts carry a citation.

A sentence fails when it cites a number that is not one of the run's sources, or when it states
a number (an amount, a percentage, a count or a date) or names a person without citing anything.
"""

import re
from collections.abc import Collection
from typing import Final

from verve.ai.guardrails.numbers import CHECKED_KINDS, NumberKind, numbers_in
from verve.ai.guardrails.scope import DirectoryIndex
from verve.ai.guardrails.verdicts import GuardCheck, Verdict, passing

CITATION: Final = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# The numbers that are facts to cite: amounts, percentages, counts, and dates.
FACT_KINDS: Final = CHECKED_KINDS | {NumberKind.DATE_PART}


def cited(sentence: str) -> list[int]:
    """Return the source numbers a sentence cites, each once, in the order they first appear."""
    found = [int(n) for group in CITATION.findall(sentence) for n in group.split(",")]
    return list(dict.fromkeys(found))


def check_citations(
    sentence: str, sources: Collection[int], index: DirectoryIndex | None = None
) -> Verdict:
    """Check the citations of `sentence` against the run's source numbers.

    Args:
        sentence: The sentence.
        sources: The numbers of the run's sources.
        index: The directory, to tell that a sentence names a person; without it, only numbers
            make a sentence need a citation.

    Returns:
        A failing verdict saying what is wrong, or a passing one.
    """
    numbers = cited(sentence)
    unknown = [n for n in numbers if n not in sources]
    if unknown:
        return _failing(f"cites [{unknown[0]}], which is not a source")
    if numbers:
        return passing(GuardCheck.CITATIONS)
    if any(mention.kind in FACT_KINDS for mention in numbers_in(sentence)):
        return _failing("states a number without a citation")
    if index is not None and index.mentions(sentence):
        return _failing("names a person without a citation")
    return passing(GuardCheck.CITATIONS)


def _failing(detail: str) -> Verdict:
    return Verdict(check=GuardCheck.CITATIONS, ok=False, detail=detail)
