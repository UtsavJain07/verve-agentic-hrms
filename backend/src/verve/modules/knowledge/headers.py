"""Contextual headers: what every passage says about where it comes from.

A passage is embedded and searched with its header, so a passage that never names its policy
("Carry forward is capped at 30 days") is still found for "earned leave carry forward". The
header reads "Leave policy (v2, effective 1 April 2026), 6. Earned leave, Carry forward", with
`SECTION_SEPARATOR` (a single right-pointing angle quotation mark between spaces) where the
commas are: the policy's title, the version and the day it takes effect, then each section above
the passage.

A header holds at most 80 tokens of the embedding model and 600 characters. A longer one keeps
its first and last sections with `…` for those between them; then only `…` and the last section;
then the last section is cut to the room left; a title too long for even that is cut itself.
"""

from collections.abc import Sequence
from datetime import date
from typing import Final

from verve.ai.text.tokens import count_tokens, truncate_tokens
from verve.modules.knowledge.limits import HEADER_CAP_TOKENS, HEADER_MAX_CHARACTERS

MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
SECTION_SEPARATOR: Final = " \u203a "
ELLIPSIS: Final = "\u2026"
# A shortened path keeps its first and last sections.
KEPT_SECTIONS: Final = 2


def long_date(day: date) -> str:
    """Return a day as "1 April 2026", in English whatever the process's locale."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def version_label(title: str, number: int, effective_from: date) -> str:
    """Return "Leave policy (v2, effective 1 April 2026)"."""
    return f"{title} (v{number}, effective {long_date(effective_from)})"


def contextual_header(
    title: str, number: int, effective_from: date, section_path: Sequence[str]
) -> str:
    """Return a passage's header: the version's label, then its sections; see the module.

    Args:
        title: The policy's title as of the version.
        number: The version's number.
        effective_from: The day the version takes effect.
        section_path: The headings above the passage, outermost first.

    Returns:
        The header, within 80 tokens and 600 characters.
    """
    label = version_label(title, number, effective_from)
    for sections in _shortenings(section_path):
        header = SECTION_SEPARATOR.join([label, *sections])
        if _fits(header):
            return header
    if section_path:
        prefix = SECTION_SEPARATOR.join([label, ELLIPSIS] if len(section_path) > 1 else [label])
        cut = _cut_last(prefix, section_path[-1])
        if cut is not None:
            return cut
    return _cut(label)


def _shortenings(section_path: Sequence[str]) -> list[list[str]]:
    """Return the section lists to try, longest first."""
    path = list(section_path)
    tries = [path]
    if len(path) > KEPT_SECTIONS:
        tries.append([path[0], ELLIPSIS, path[-1]])
    if len(path) > 1:
        tries.append([ELLIPSIS, path[-1]])
    return tries


def _cut_last(prefix: str, last: str) -> str | None:
    """Return `prefix` and as much of the last section as fits; `None` if none of it fits."""
    joined = prefix + SECTION_SEPARATOR
    room = HEADER_CAP_TOKENS - count_tokens(joined)
    characters = HEADER_MAX_CHARACTERS - len(joined)
    while room > 0 and characters > 0:
        piece = truncate_tokens(last[:characters], room).rstrip()
        if piece and _fits(joined + piece):
            return joined + piece
        room -= 1
    return None


def _cut(label: str) -> str:
    """Return as much of the label as fits; never empty."""
    piece = truncate_tokens(label[:HEADER_MAX_CHARACTERS], HEADER_CAP_TOKENS).rstrip()
    return piece or label[:1]


def _fits(header: str) -> bool:
    return len(header) <= HEADER_MAX_CHARACTERS and count_tokens(header) <= HEADER_CAP_TOKENS
