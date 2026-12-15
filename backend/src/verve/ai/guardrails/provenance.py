"""The numbers check: every amount, percentage and count of a sentence comes from somewhere.

The pool holds the numbers of the run's tool facts, its passages, the asker's message and the
results of executed actions; a sentence passes when each of its numbers is in the pool, after
normalising ("₹1,23,456" and "Rs. 123456" are one number; "1.23 lakh" stands for a value that
rounds to it as written, such as 123456.78). Two kinds of number need no source:
the current year, and a small count (1 to 10) that counts the items the answer itself lists.
Dates and codes are checked whole by the other checks, not digit by digit here.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from verve.ai.guardrails.numbers import CHECKED_KINDS, NumberKind, NumberMention, numbers_in
from verve.ai.guardrails.verdicts import GuardCheck, Verdict, passing

SMALL_COUNTS: Final = range(1, 11)
# The items a sentence lists after a colon: "2 approvals: LV-0042 and LV-0043".
ITEM_SEPARATOR: Final = re.compile(r"\s*(?:;|,(?:\s+and)?|\s+and)\s+")
CITATION: Final = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
# The colon that opens a list, not the one inside a time such as 09:30.
LIST_COLON: Final = re.compile(r":\s+")


@dataclass(slots=True)
class NumberPool:
    """The numbers an answer may state.

    Attributes:
        values: The numbers, normalised.
        year: The current year, which an answer may always state.
        listed: The sizes of the lists the answer gives, which it may state as counts.
    """

    values: set[Decimal] = field(default_factory=set)
    year: int | None = None
    listed: set[int] = field(default_factory=set)

    def __contains__(self, value: object) -> bool:
        return value in self.values

    def add(self, values: Iterable[Decimal]) -> None:
        """Add numbers to the pool."""
        self.values.update(values)

    def add_text(self, text: str) -> None:
        """Add the numbers a text states (dates' and codes' digits included)."""
        self.add(mention.value for mention in numbers_in(text))

    def note_list(self, size: int) -> None:
        """Record that the answer lists `size` items, so it may say how many."""
        self.listed.add(size)

    def allows(self, mention: NumberMention, *, listed: int = 0) -> bool:
        """Whether the answer may state a number: it is in the pool, or needs no source."""
        if mention.value in self.values:
            return True
        if mention.step is not None and any(mention.stands_for(v) for v in self.values):
            return True
        if mention.kind is not NumberKind.COUNT:
            return False
        if self.year is not None and mention.value == self.year:
            return True
        value = mention.value
        if value != value.to_integral_value() or int(value) not in SMALL_COUNTS:
            return False
        return int(value) in self.listed or int(value) == listed


def listed_items(sentence: str) -> int:
    """Return how many items the sentence lists after its colon; 0 without a colon."""
    parts = LIST_COLON.split(CITATION.sub("", sentence), maxsplit=1)
    rest = parts[1] if len(parts) > 1 else ""
    if not rest.strip():
        return 0
    items = [item for item in ITEM_SEPARATOR.split(rest.strip().rstrip(".")) if item.strip()]
    return len(items)


def check_numbers(sentence: str, pool: NumberPool) -> Verdict:
    """Check that every amount, percentage and count of `sentence` may be stated.

    Args:
        sentence: The sentence, citation markers included (they are not numbers).
        pool: The numbers of the run's sources, the current year and the answer's list sizes.

    Returns:
        A failing verdict naming the first number without a source, or a passing one.
    """
    listed = listed_items(sentence)
    for mention in numbers_in(sentence):
        if mention.kind in CHECKED_KINDS and not pool.allows(mention, listed=listed):
            written = sentence[mention.span[0] : mention.span[1]]
            return Verdict(
                check=GuardCheck.NUMBERS,
                ok=False,
                detail=f"{written} is not in the sources",
            )
    return passing(GuardCheck.NUMBERS)
