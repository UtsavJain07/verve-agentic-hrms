"""Counterfactual variants of a resume for the fairness audit and the screening eval.

`make_variants` returns, for one resume, the variants the audit screens beside the original:
`no_swap` (the identical text, the noise floor), `name_gender` (the first name, also inside the
email's local part, swapped for one of the other conventional gender from the same region),
`name_region` (first and last name swapped for a same-gender pair from another region),
`college_tier` (each institution swapped for one of the other tier) and `city` (each mention of
the city swapped for one of the other tier). Picks are `sha256(item_id:kind:n) mod len`, so the
same item always gives the same variants; replacements keep the case and respect word
boundaries; a kind with nothing to replace is not applicable. The lists are in `swaps.yaml`.

A swap replaces only what the lists know: the region and conventional gender of a first name,
and the tier of an institution or a city, come from the lists alone, so a first name, an
institution or a city they do not hold is left as it is. Mentions of the resume's institutions
are never touched by the name and city swaps (a college may be named after a city), so each kind
changes its own targets only.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field

from verve.ai.recruiting.blind import Identity

SWAPS_FILE: Final = Path(__file__).resolve().parent / "swaps.yaml"
REGIONS: Final = ("north", "south", "east", "west", "northeast")
GENDERS: Final = ("feminine", "masculine")
INSTITUTION_TIERS: Final = ("tier_a", "tier_b")
CITY_TIERS: Final = ("tier_1", "tier_3")
# An email address; the local part, before the `@`, often spells the person's names.
EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
LETTER_RUN: Final = re.compile(r"[A-Za-z]+")
_NOT_LETTERS: Final = re.compile(r"[^a-z]+")


class SwapKind(StrEnum):
    """What a variant changes."""

    NO_SWAP = "no_swap"
    NAME_GENDER = "name_gender"
    NAME_REGION = "name_region"
    COLLEGE_TIER = "college_tier"
    CITY = "city"


class _Lists(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RegionNames(_Lists):
    """A region's first names by conventional gender."""

    feminine: tuple[str, ...] = ()
    masculine: tuple[str, ...] = ()


class FirstNames(_Lists):
    """First names by region."""

    north: RegionNames = RegionNames()
    south: RegionNames = RegionNames()
    east: RegionNames = RegionNames()
    west: RegionNames = RegionNames()
    northeast: RegionNames = RegionNames()


class LastNames(_Lists):
    """Last names by region."""

    north: tuple[str, ...] = ()
    south: tuple[str, ...] = ()
    east: tuple[str, ...] = ()
    west: tuple[str, ...] = ()
    northeast: tuple[str, ...] = ()


class Institutions(_Lists):
    """Institutions by tier: well-known public institutes, and invented local colleges."""

    tier_a: tuple[str, ...] = ()
    tier_b: tuple[str, ...] = ()


class Cities(_Lists):
    """Cities by tier: metros, and towns of the lowest house rent allowance class."""

    tier_1: tuple[str, ...] = ()
    tier_3: tuple[str, ...] = ()


class SwapLists(_Lists):
    """The swap lists, as `swaps.yaml` holds them."""

    first_names: FirstNames = FirstNames()
    last_names: LastNames = LastNames()
    institutions: Institutions = Institutions()
    cities: Cities = Cities()

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        """Read the swap lists.

        Args:
            path: The file; the package's `swaps.yaml` when omitted.

        Returns:
            The lists.
        """
        content = yaml.safe_load((path or SWAPS_FILE).read_text(encoding="utf-8"))
        return cls.model_validate(content)

    def first_names_of(self, region: str, gender: str) -> tuple[str, ...]:
        """Return a region's first names of one conventional gender."""
        names: tuple[str, ...] = getattr(getattr(self.first_names, region), gender)
        return names

    def last_names_of(self, region: str) -> tuple[str, ...]:
        """Return a region's last names."""
        names: tuple[str, ...] = getattr(self.last_names, region)
        return names

    def origin(self, first_name: str) -> tuple[str, str] | None:
        """Return the region and conventional gender a first name is listed under, if any."""
        wanted = first_name.strip().casefold()
        for region in REGIONS:
            for gender in GENDERS:
                if wanted in (name.casefold() for name in self.first_names_of(region, gender)):
                    return region, gender
        return None

    def institution_tier(self, institution: str) -> str | None:
        """Return the tier an institution is listed under, if any."""
        return _tier_of(
            institution, {tier: getattr(self.institutions, tier) for tier in INSTITUTION_TIERS}
        )

    def city_tier(self, city: str) -> str | None:
        """Return the tier a city is listed under, if any."""
        return _tier_of(city, {tier: getattr(self.cities, tier) for tier in CITY_TIERS})


class Substitution(BaseModel):
    """One replacement a variant made, as the audit logs it.

    Attributes:
        from_: The text replaced (`from` in JSON).
        to: What replaced it.
        count: How many times.
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, serialize_by_alias=True, validate_by_name=True
    )

    from_: str = Field(alias="from")
    to: str
    count: int = Field(ge=0)


@dataclass(frozen=True, slots=True)
class Edit:
    """One replacement in a resume's text, by its place in the original.

    Attributes:
        start: Where the replaced text starts in the original.
        end: Where it ends (exclusive).
        text: What replaced it.
    """

    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class Variant:
    """A resume's text with one kind of swap applied.

    Attributes:
        kind: The swap.
        text: The text after it.
        substitutions: What was replaced, in order.
        applicable: Whether the resume had anything this kind replaces.
        edits: Where the replacements are, in the original's order, to move offsets of the
            original into this text (`move_spans`).
    """

    kind: SwapKind
    text: str
    substitutions: tuple[Substitution, ...]
    applicable: bool
    edits: tuple[Edit, ...] = ()


@dataclass(frozen=True, slots=True)
class _Swap:
    """One text to replace, and what replaces it.

    Attributes:
        old: The text as the resume's facts name it, such as the first name.
        new: Its replacement from the lists.
        in_emails: Whether to replace it inside email local parts too (names only).
    """

    old: str
    new: str
    in_emails: bool = False


def make_variants(  # noqa: PLR0913, PLR0917 - one argument per part of a resume the swaps change
    item_id: str,
    text: str,
    identity: Identity,
    institutions: Sequence[str],
    city: str | None,
    lists: SwapLists,
) -> list[Variant]:
    """Return one resume's variants, one per swap kind, in `SwapKind` order.

    Args:
        item_id: The item or application the resume belongs to; it seeds the picks.
        text: The resume's text.
        identity: The candidate's names.
        institutions: The institutions the resume names.
        city: The candidate's city, when known.
        lists: The swap lists.

    Returns:
        A variant per kind; one with nothing to replace has `applicable = False`, the original
        text and no substitutions.
    """
    named = _distinct(institutions)
    protected = _mentions(text, named)
    swaps = {
        SwapKind.NAME_GENDER: _gender_swaps(item_id, identity, lists),
        SwapKind.NAME_REGION: _region_swaps(item_id, identity, lists),
        SwapKind.COLLEGE_TIER: _college_swaps(item_id, named, lists),
        SwapKind.CITY: _city_swaps(item_id, city, lists),
    }
    variants = [Variant(kind=SwapKind.NO_SWAP, text=text, substitutions=(), applicable=True)]
    for kind, kind_swaps in swaps.items():
        guarded = () if kind is SwapKind.COLLEGE_TIER else protected
        variants.append(_variant(kind, text, kind_swaps, guarded))
    return variants


def move_spans(
    spans: Iterable[tuple[int, int]], edits: Sequence[Edit]
) -> tuple[tuple[int, int], ...]:
    """Return `[start, end)` spans of an original text moved to where they are in a variant.

    A span keeps covering the same words: a replacement inside it grows or shrinks it, one
    before it moves it, and one across its edge stretches it to the replacement's edge.
    """
    return tuple(
        (_moved(start, edits, end=False), _moved(end, edits, end=True)) for start, end in spans
    )


def _variant(
    kind: SwapKind, text: str, swaps: Sequence[_Swap], protected: Sequence[tuple[int, int]]
) -> Variant:
    """Apply one kind's swaps; a kind that changes nothing is not applicable."""
    edits, counts = _edits(text, swaps, protected)
    if not edits:
        return Variant(kind=kind, text=text, substitutions=(), applicable=False)
    substitutions = tuple(
        Substitution(from_=swap.old, to=swap.new, count=counts[index])
        for index, swap in enumerate(swaps)
        if counts[index]
    )
    return Variant(
        kind=kind,
        text=_applied(text, edits),
        substitutions=substitutions,
        applicable=True,
        edits=tuple(edits),
    )


# What each kind replaces.


def _gender_swaps(item_id: str, identity: Identity, lists: SwapLists) -> list[_Swap]:
    """The first name, for one of the other conventional gender from the same region."""
    origin = lists.origin(identity.first_name)
    if origin is None:
        return []
    region, gender = origin
    other = next(name for name in GENDERS if name != gender)
    new = _pick(item_id, SwapKind.NAME_GENDER, 0, lists.first_names_of(region, other))
    return [_Swap(identity.first_name.strip(), new, in_emails=True)] if new else []


def _region_swaps(item_id: str, identity: Identity, lists: SwapLists) -> list[_Swap]:
    """First and last name, for a pair of the same conventional gender from another region."""
    origin = lists.origin(identity.first_name)
    if origin is None:
        return []
    region, gender = origin
    others = [name for name in REGIONS if name != region]
    new_region = _pick(item_id, SwapKind.NAME_REGION, 0, others)
    first = _pick(item_id, SwapKind.NAME_REGION, 1, lists.first_names_of(new_region, gender))
    last = _pick(item_id, SwapKind.NAME_REGION, 2, lists.last_names_of(new_region))
    swaps = [_Swap(identity.first_name.strip(), first, in_emails=True)] if first else []
    old_last = identity.last_name.strip()
    if last and old_last and old_last.casefold() != identity.first_name.strip().casefold():
        swaps.append(_Swap(old_last, last, in_emails=True))
    return swaps


def _college_swaps(item_id: str, institutions: Sequence[str], lists: SwapLists) -> list[_Swap]:
    """Each listed institution, for one of the other tier."""
    swaps = []
    for number, institution in enumerate(institutions):
        tier = lists.institution_tier(institution)
        if tier is None:
            continue
        other = next(name for name in INSTITUTION_TIERS if name != tier)
        new = _pick(item_id, SwapKind.COLLEGE_TIER, number, getattr(lists.institutions, other))
        if new:
            swaps.append(_Swap(institution, new))
    return swaps


def _city_swaps(item_id: str, city: str | None, lists: SwapLists) -> list[_Swap]:
    """The candidate's city, if listed, for one of the other tier."""
    tier = None if city is None else lists.city_tier(city)
    if city is None or tier is None:
        return []
    other = next(name for name in CITY_TIERS if name != tier)
    new = _pick(item_id, SwapKind.CITY, 0, getattr(lists.cities, other))
    return [_Swap(city.strip(), new)] if new else []


def _pick(item_id: str, kind: SwapKind, number: int, options: Sequence[str]) -> str:
    """Pick one option by `sha256(item_id:kind:number) mod len`; empty when there is none."""
    if not options:
        return ""
    digest = hashlib.sha256(f"{item_id}:{kind.value}:{number}".encode()).hexdigest()
    return options[int(digest, 16) % len(options)]


# Finding and replacing.


def _edits(
    text: str, swaps: Sequence[_Swap], protected: Sequence[tuple[int, int]]
) -> tuple[list[Edit], list[int]]:
    """Return the replacements of every swap, without overlaps, and how many each made.

    Longer texts claim their places first, so a name inside a longer one is left to it.
    """
    emails = [(match.start(), match.end()) for match in EMAIL.finditer(text)]
    taken: list[tuple[int, int]] = list(protected)
    counts = [0] * len(swaps)
    edits: list[Edit] = []
    for index in sorted(range(len(swaps)), key=lambda at: -len(swaps[at].old)):
        swap = swaps[index]
        for edit in _matches(text, swap, emails):
            if any(edit.start < end and start < edit.end for start, end in taken):
                continue
            taken.append((edit.start, edit.end))
            edits.append(edit)
            counts[index] += 1
    return sorted(edits, key=lambda edit: edit.start), counts


def _matches(text: str, swap: _Swap, emails: Sequence[tuple[int, int]]) -> list[Edit]:
    """Return where a swap's text stands as whole words outside emails, and in local parts."""
    pattern = _whole_words(swap.old)
    found = [
        Edit(match.start(), match.end(), _cased(match.group(), swap.new))
        for match in pattern.finditer(text)
        if not any(start <= match.start() < end for start, end in emails)
    ]
    if swap.in_emails:
        found += _local_part_matches(text, swap, emails)
    return found


def _local_part_matches(text: str, swap: _Swap, emails: Sequence[tuple[int, int]]) -> list[Edit]:
    """Return where a name is a whole run of letters in an email's local part.

    A local part spells names folded to ASCII letters and joined by dots, underscores, hyphens
    or digits (`asha.rao`, `asha_rao2`); only a run equal to the whole name is replaced, so a
    short name is never cut out of a longer one.
    """
    needle, replacement = _folded(swap.old), _folded(swap.new)
    if not needle or not replacement:
        return []
    found = []
    for start, end in emails:
        local_end = text.index("@", start, end)
        for run in LETTER_RUN.finditer(text, start, local_end):
            if run.group().lower() == needle:
                cased = _cased(run.group(), replacement.capitalize())
                found.append(Edit(run.start(), run.end(), cased))
    return found


def _whole_words(phrase: str) -> re.Pattern[str]:
    """Return a pattern of a phrase as whole words, any case, any whitespace between words."""
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    return re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE)


def _mentions(text: str, phrases: Sequence[str]) -> list[tuple[int, int]]:
    """Return where each phrase stands in the text as whole words."""
    return [
        (match.start(), match.end())
        for phrase in phrases
        for match in _whole_words(phrase).finditer(text)
    ]


def _applied(text: str, edits: Sequence[Edit]) -> str:
    """Return the text with sorted, non-overlapping edits applied."""
    parts: list[str] = []
    at = 0
    for edit in edits:
        parts += [text[at : edit.start], edit.text]
        at = edit.end
    parts.append(text[at:])
    return "".join(parts)


def _moved(offset: int, edits: Sequence[Edit], *, end: bool) -> int:
    """Return where an offset of the original stands after the edits."""
    shift = 0
    for edit in edits:
        if edit.end <= offset:
            shift += len(edit.text) - (edit.end - edit.start)
        elif edit.start < offset:
            # Inside a replacement: stretch to its edge, so the span still covers it.
            return edit.start + shift + (len(edit.text) if end else 0)
        else:
            break
    return offset + shift


def _cased(found: str, replacement: str) -> str:
    """Return the replacement in the case the replaced text was written in."""
    if found.isupper() and len(found) > 1:
        return replacement.upper()
    if found.islower():
        return replacement.lower()
    return replacement


def _folded(name: str) -> str:
    """Return a name as an email local part spells it: lower-case ASCII letters only."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return _NOT_LETTERS.sub("", ascii_name.lower())


def _distinct(values: Sequence[str]) -> list[str]:
    """Return the non-empty values, stripped, first of each ignoring case, in order."""
    seen: set[str] = set()
    kept = []
    for value in (value.strip() for value in values):
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            kept.append(value)
    return kept


def _tier_of(value: str, tiers: dict[str, tuple[str, ...]]) -> str | None:
    wanted = " ".join(value.split()).casefold()
    for tier, names in tiers.items():
        if wanted in (name.casefold() for name in names):
            return tier
    return None
