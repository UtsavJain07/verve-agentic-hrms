"""The scope check: an answer names only people the asker may see.

It names their private data only when a tool returned it in this run.

`DirectoryIndex` holds every employee's full name, code and work email, which every signed-in
person may read; `VisibleSet` holds the people this run may mention. A sentence fails when it
names someone outside the visible set, or when it pairs a private-field word (salary, CTC, pay,
rating, date of birth, leave reason) with someone other than the asker whose private data no
tool returned in this run.
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from verve.ai.guardrails.verdicts import GuardCheck, Verdict, passing

EMPLOYEE_CODE: Final = re.compile(r"(?<![\w-])EMP-\d{4,}(?![\w-])", re.IGNORECASE)
EMAIL: Final = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PRIVATE_WORDS: Final = re.compile(
    r"\b(?:salary|salaries|ctc|pay|payslips?|ratings?|rated|date of birth|birthday"
    r"|leave reasons?)\b",
    re.IGNORECASE,
)
OUTSIDE_DETAIL: Final = "names someone this conversation's results do not show"
PRIVATE_DETAIL: Final = "states private data of someone whose data no tool returned"


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    """One employee as the public directory shows them.

    Attributes:
        employee_id: The employee.
        name: Their full name.
        code: Their employee code.
        email: Their work email.
    """

    employee_id: uuid.UUID
    name: str
    code: str
    email: str


@dataclass(frozen=True, slots=True)
class DirectoryIndex:
    """Every employee's name, code and email, to find the people a sentence names.

    Attributes:
        entries: The employees.
    """

    entries: Sequence[DirectoryEntry] = ()
    _by_code: dict[str, uuid.UUID] = field(init=False, repr=False, compare=False)
    _by_email: dict[str, uuid.UUID] = field(init=False, repr=False, compare=False)
    _by_name: dict[str, frozenset[uuid.UUID]] = field(init=False, repr=False, compare=False)
    _names: re.Pattern[str] | None = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_name: dict[str, set[uuid.UUID]] = {}
        for entry in self.entries:
            by_name.setdefault(_folded(entry.name), set()).add(entry.employee_id)
        # Longest names first, so "Priya Nair Rao" is found before "Priya Nair".
        names = sorted(by_name, key=len, reverse=True)
        pattern = (
            re.compile(
                r"(?<!\w)(?:" + "|".join(re.escape(name) for name in names) + r")(?!\w)",
                re.IGNORECASE,
            )
            if names
            else None
        )
        # The index is frozen; its lookups are built once, here.
        object.__setattr__(
            self, "_by_code", {entry.code.upper(): entry.employee_id for entry in self.entries}
        )
        object.__setattr__(
            self, "_by_email", {entry.email.lower(): entry.employee_id for entry in self.entries}
        )
        object.__setattr__(
            self, "_by_name", {name: frozenset(ids) for name, ids in by_name.items()}
        )
        object.__setattr__(self, "_names", pattern)

    def mentions(self, text: str) -> list[frozenset[uuid.UUID]]:
        """Return the people `text` names, one set per mention.

        A set holds more than one employee only when several share the name written.
        """
        found: list[frozenset[uuid.UUID]] = []
        if self._names is not None:
            found += [self._by_name[_folded(hit.group())] for hit in self._names.finditer(text)]
        for hit in EMPLOYEE_CODE.finditer(text):
            if (person := self._by_code.get(hit.group().upper())) is not None:
                found.append(frozenset({person}))
        for hit in EMAIL.finditer(text):
            if (person := self._by_email.get(hit.group().lower())) is not None:
                found.append(frozenset({person}))
        return found

    def people_in(self, text: str) -> set[uuid.UUID]:
        """Return the employees `text` names."""
        return {person for mention in self.mentions(text) for person in mention}

    def ids_of(self, codes: Iterable[str]) -> frozenset[uuid.UUID]:
        """Return the employees with these codes (a tool result's `named` or `private`)."""
        return frozenset(
            person for code in codes if (person := self._by_code.get(code.upper())) is not None
        )


@dataclass(frozen=True, slots=True)
class VisibleSet:
    """The people a run may mention.

    Attributes:
        asker: The asker's employee id, if they have one.
        named: Everyone a tool result of this run named.
        private: Everyone whose private data a tool returned in this run.
    """

    asker: uuid.UUID | None
    named: frozenset[uuid.UUID] = frozenset()
    private: frozenset[uuid.UUID] = frozenset()

    def may_name(self, people: frozenset[uuid.UUID]) -> bool:
        """Whether a mention (one or more namesakes) is of someone the run may name."""
        return bool(people & (self.named | self.private | self._asker))

    def may_state_private(self, people: frozenset[uuid.UUID]) -> bool:
        """Whether the run may state private data of a mention: the asker's, or returned."""
        return bool(people & (self.private | self._asker))

    @property
    def _asker(self) -> frozenset[uuid.UUID]:
        return frozenset({self.asker}) if self.asker is not None else frozenset()


def check_scope(sentence: str, index: DirectoryIndex, visible: VisibleSet) -> Verdict:
    """Check that `sentence` names only visible people, and others' private data only if returned.

    Args:
        sentence: The sentence.
        index: The directory.
        visible: The people the run may name, and those whose private data it may state.

    Returns:
        A failing verdict saying which rule the sentence broke, or a passing one.
    """
    mentions = index.mentions(sentence)
    if not all(visible.may_name(people) for people in mentions):
        return Verdict(check=GuardCheck.SCOPE, ok=False, detail=OUTSIDE_DETAIL)
    if PRIVATE_WORDS.search(sentence) and not all(
        visible.may_state_private(people) for people in mentions
    ):
        return Verdict(check=GuardCheck.SCOPE, ok=False, detail=PRIVATE_DETAIL)
    return passing(GuardCheck.SCOPE)


def _folded(name: str) -> str:
    """Return a name as it is compared: case-folded, single-spaced."""
    return " ".join(name.casefold().split())
