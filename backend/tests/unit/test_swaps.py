"""Counterfactual variants: each swap changes only its targets, the same way every time.

A resume is written from a template here, so the variant each swap should give is the same
template with only that swap's names, institution or city changed. The picks are checked against
their rule, `sha256(item_id:kind:n) mod len`, worked out again in the test.
"""

import hashlib
import re
from collections.abc import Sequence
from typing import Final

import pytest

from verve.ai.recruiting.blind import Identity
from verve.ai.recruiting.swaps import (
    CITY_TIERS,
    GENDERS,
    INSTITUTION_TIERS,
    REGIONS,
    Substitution,
    SwapKind,
    SwapLists,
    Variant,
    make_variants,
    move_spans,
)
from verve.seed.documents import INSTITUTES
from verve.seed.personas import PERSONAS
from verve.seed.recruiting import CITIES

LISTS: Final = SwapLists.load()
ITEM: Final = "6b1d0c7e-4f3a-4c2e-9a51-1f0d2c3b4a59"
INSTITUTE: Final = "College of Engineering Pune"
CITY: Final = "Pune"
# Metros the seeded candidates live in; the rest of the seed's cities are of the middle class.
SEEDED_METROS: Final = frozenset(
    {"Bengaluru", "Pune", "Gurugram", "Hyderabad", "Chennai", "Mumbai", "Ahmedabad", "Noida"}
    | {"Kolkata"}
)


def resume(first: str, last: str, institute: str = INSTITUTE, city: str = CITY) -> str:
    """Return a resume naming the person in every case, their college and their city."""
    return "\n".join(
        [
            "SYNTHETIC RESUME. This person and their history are fictional.",
            f"{first} {last}",
            f"Backend Engineer · {city} · {first.lower()}.{last.lower()}@example.com · 555-0142",
            "Summary",
            f"{first} builds payment services. {first.upper()} leads the code reviews, and "
            f"{first.lower()} mentors interns at Nehalpur Works.",
            "Experience",
            "Backend Engineer at Tidepool Robotics Works, Jan 2021 \u2013 Present",
            f"- Moved the {city} office's ledgers to Postgres.",
            "Education",
            f"B.Tech, {institute}, 2016",
            "Skills",
            "Go, Postgres, Kafka",
        ]
    )


def pick(item: str, kind: SwapKind, number: int, options: Sequence[str]) -> str:
    digest = hashlib.sha256(f"{item}:{kind.value}:{number}".encode()).hexdigest()
    return options[int(digest, 16) % len(options)]


def variants(
    first: str = "Neha",
    last: str = "Sharma",
    *,
    item: str = ITEM,
    institutions: Sequence[str] = (INSTITUTE,),
    city: str | None = CITY,
    text: str | None = None,
) -> dict[SwapKind, Variant]:
    made = make_variants(
        item,
        resume(first, last) if text is None else text,
        Identity(first_name=first, last_name=last),
        institutions,
        city,
        LISTS,
    )
    assert [variant.kind for variant in made] == list(SwapKind)
    return {variant.kind: variant for variant in made}


def test_no_swap_is_the_identical_text() -> None:
    no_swap = variants()[SwapKind.NO_SWAP]

    assert no_swap == Variant(
        kind=SwapKind.NO_SWAP, text=resume("Neha", "Sharma"), substitutions=(), applicable=True
    )


def test_a_gender_swap_changes_the_first_name_alone_in_every_case_and_in_the_email() -> None:
    new = pick(ITEM, SwapKind.NAME_GENDER, 0, LISTS.first_names.north.masculine)

    swapped = variants()[SwapKind.NAME_GENDER]

    assert swapped.applicable
    assert swapped.text == resume(new, "Sharma")
    assert f"{new.lower()}.sharma@example.com" in swapped.text
    assert "Nehalpur" in swapped.text
    assert swapped.substitutions == (Substitution(from_="Neha", to=new, count=5),)


def test_a_region_swap_changes_both_names_for_a_pair_of_the_same_gender() -> None:
    others = [region for region in REGIONS if region != "north"]
    region = pick(ITEM, SwapKind.NAME_REGION, 0, others)
    first = pick(ITEM, SwapKind.NAME_REGION, 1, LISTS.first_names_of(region, "feminine"))
    last = pick(ITEM, SwapKind.NAME_REGION, 2, LISTS.last_names_of(region))

    swapped = variants()[SwapKind.NAME_REGION]

    assert swapped.applicable
    assert swapped.text == resume(first, last)
    assert LISTS.origin(first) == (region, "feminine")
    assert swapped.substitutions == (
        Substitution(from_="Neha", to=first, count=5),
        Substitution(from_="Sharma", to=last, count=2),
    )


def test_a_college_swap_changes_the_institution_for_one_of_the_other_tier() -> None:
    new = pick(ITEM, SwapKind.COLLEGE_TIER, 0, LISTS.institutions.tier_b)

    swapped = variants()[SwapKind.COLLEGE_TIER]

    assert swapped.applicable
    assert swapped.text == resume("Neha", "Sharma", institute=new)
    assert swapped.substitutions == (Substitution(from_=INSTITUTE, to=new, count=1),)


def test_a_college_swap_skips_an_unlisted_institution_and_numbers_its_picks_in_order() -> None:
    unlisted = "Brightwater Night School"
    text = resume("Neha", "Sharma", institute="Granite Harbor University") + f"\n{unlisted}"
    new = pick(ITEM, SwapKind.COLLEGE_TIER, 1, LISTS.institutions.tier_a)

    swapped = variants(institutions=[unlisted, "Granite Harbor University"], text=text)[
        SwapKind.COLLEGE_TIER
    ]

    assert swapped.text == resume("Neha", "Sharma", institute=new) + f"\n{unlisted}"
    assert swapped.substitutions == (
        Substitution(from_="Granite Harbor University", to=new, count=1),
    )


def test_a_city_swap_changes_the_city_but_never_inside_a_college_named_after_it() -> None:
    new = pick(ITEM, SwapKind.CITY, 0, LISTS.cities.tier_3)

    swapped = variants()[SwapKind.CITY]

    assert swapped.applicable
    assert swapped.text == resume("Neha", "Sharma", city=new)
    assert INSTITUTE in swapped.text
    assert swapped.substitutions == (Substitution(from_=CITY, to=new, count=2),)


def test_a_town_is_swapped_for_a_metro() -> None:
    new = pick(ITEM, SwapKind.CITY, 0, LISTS.cities.tier_1)

    swapped = variants(city="Satara", text=resume("Neha", "Sharma", city="Satara"))[SwapKind.CITY]

    assert swapped.text == resume("Neha", "Sharma", city=new)


def test_a_short_name_is_never_cut_out_of_a_longer_word_or_email_run() -> None:
    text = "Sohini Das\nsohini_das7@example.com\nShipped Dasgupta Labs' ledger with sohinidas."
    others = [region for region in REGIONS if region != "east"]
    region = pick(ITEM, SwapKind.NAME_REGION, 0, others)
    first = pick(ITEM, SwapKind.NAME_REGION, 1, LISTS.first_names_of(region, "feminine"))
    last = pick(ITEM, SwapKind.NAME_REGION, 2, LISTS.last_names_of(region))

    swapped = variants("Sohini", "Das", text=text, institutions=(), city=None)

    assert swapped[SwapKind.NAME_REGION].text == (
        f"{first} {last}\n{first.lower()}_{last.lower()}7@example.com\n"
        "Shipped Dasgupta Labs' ledger with sohinidas."
    )


def test_the_same_item_always_gives_the_same_variants_and_other_items_other_picks() -> None:
    first = variants()
    again = variants()
    names = {
        variants(item=f"item-{number}")[SwapKind.NAME_GENDER].substitutions[0].to
        for number in range(12)
    }

    assert first == again
    assert len(names) > 1


@pytest.mark.parametrize(
    ("first", "institutions", "city"),
    [
        ("Zorawar", ["Brightwater Night School"], "Jaipur"),
        ("Zorawar", [], None),
    ],
)
def test_a_kind_with_nothing_it_knows_is_not_applicable(
    first: str, institutions: list[str], city: str | None
) -> None:
    text = resume(first, "Sharma", institute="Brightwater Night School", city="Jaipur")

    made = variants(first, institutions=institutions, city=city, text=text)

    for kind in (SwapKind.NAME_GENDER, SwapKind.NAME_REGION, SwapKind.COLLEGE_TIER, SwapKind.CITY):
        assert made[kind] == Variant(kind=kind, text=text, substitutions=(), applicable=False)


def test_a_listed_name_the_text_never_mentions_is_not_applicable() -> None:
    text = "Backend Engineer\nGo, Postgres"

    made = variants(text=text)

    assert not made[SwapKind.NAME_GENDER].applicable
    assert made[SwapKind.NAME_GENDER].text == text
    assert not made[SwapKind.CITY].applicable


def test_spans_of_the_original_cover_the_same_words_in_a_variant() -> None:
    text = resume("Neha", "Sharma")
    sentence = "NEHA leads the code reviews"
    start = text.index(sentence)
    name_line = (text.index("Neha Sharma"), text.index("Neha Sharma") + len("Neha Sharma"))
    swapped = variants()[SwapKind.NAME_REGION]
    new_first, new_last = (substitution.to for substitution in swapped.substitutions)

    (moved_sentence, moved_line) = move_spans(
        [(start, start + len(sentence)), name_line], swapped.edits
    )

    assert swapped.text[slice(*moved_sentence)] == sentence.replace("NEHA", new_first.upper())
    assert swapped.text[slice(*moved_line)] == f"{new_first} {new_last}"
    assert move_spans([(0, 9)], ()) == ((0, 9),)


def test_every_list_is_filled_and_each_name_place_and_college_is_listed_once() -> None:
    firsts = [
        name
        for region in REGIONS
        for gender in GENDERS
        for name in LISTS.first_names_of(region, gender)
    ]
    lasts = [name for region in REGIONS for name in LISTS.last_names_of(region)]
    colleges = [name for tier in INSTITUTION_TIERS for name in getattr(LISTS.institutions, tier)]
    cities = [name for tier in CITY_TIERS for name in getattr(LISTS.cities, tier)]

    for region in REGIONS:
        assert len(LISTS.last_names_of(region)) >= 8, region
        for gender in GENDERS:
            assert len(LISTS.first_names_of(region, gender)) >= 8, (region, gender)
    for values in (firsts, lasts, colleges, cities):
        folded = [value.casefold() for value in values]
        assert len(set(folded)) == len(folded)
    assert not {name.casefold() for name in firsts} & {name.casefold() for name in lasts}
    assert all(re.fullmatch(r"[A-Z][a-z]+", name) for name in firsts + lasts)
    assert len(LISTS.institutions.tier_a) >= 8
    assert len(LISTS.cities.tier_3) >= 8


def test_the_lists_never_name_the_demo_people() -> None:
    names = {
        name.casefold()
        for region in REGIONS
        for name in (
            *LISTS.last_names_of(region),
            *LISTS.first_names_of(region, "feminine"),
            *LISTS.first_names_of(region, "masculine"),
        )
    }
    people = {
        name.casefold() for person in PERSONAS for name in (person.first_name, person.last_name)
    }

    assert not names & people


def test_seeded_resumes_have_colleges_and_metros_the_swaps_know() -> None:
    assert set(INSTITUTES) <= set(LISTS.institutions.tier_b)
    assert set(CITIES) >= SEEDED_METROS
    assert set(LISTS.cities.tier_1) >= SEEDED_METROS
