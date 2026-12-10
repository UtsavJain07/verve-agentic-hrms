"""Fictional names and contact details for the seed: repeatable, and never real."""

import re

import pytest

from verve.seed.names import EMAIL_DOMAIN, NameSource, email_local_part

PHONE = re.compile(r"\+91 55\d{3} \d{5}")
DRAWS = 200


def draw_everything(source: NameSource) -> list[object]:
    return [
        source.person(),
        source.full_name(),
        source.street(),
        source.postcode(),
        source.phone(),
        source.digits(4),
        source.letter(),
    ]


def test_the_same_seed_gives_the_same_details() -> None:
    first, second = NameSource(7), NameSource(7)

    assert [draw_everything(first) for _ in range(20)] == [
        draw_everything(second) for _ in range(20)
    ]


def test_different_seeds_give_different_details() -> None:
    assert [NameSource(1).person() for _ in range(5)] != [NameSource(2).person() for _ in range(5)]


def test_names_have_a_first_and_a_last_part() -> None:
    source = NameSource(3)

    for _ in range(DRAWS):
        first, last = source.person()
        assert first.strip() == first
        assert first
        assert last.strip() == last
        assert last
        assert len(source.full_name().split(" ")) >= 2


def test_streets_are_one_line() -> None:
    source = NameSource(11)

    streets = [source.street() for _ in range(DRAWS)]

    assert all("\n" not in street and street.strip() == street for street in streets)
    # Some formats put the house number on its own line; those become one comma-separated line.
    assert any(", " in street for street in streets)


def test_phone_numbers_cannot_reach_a_real_mobile() -> None:
    source = NameSource(5)

    assert all(PHONE.fullmatch(source.phone()) for _ in range(DRAWS))


def test_codes_have_the_requested_shape() -> None:
    source = NameSource(9)

    for count in (1, 4, 10):
        digits = source.digits(count)
        assert len(digits) == count
        assert digits.isdigit()
    assert re.fullmatch(r"[A-Z]", source.letter())
    assert re.fullmatch(r"\d{6}", source.postcode())


@pytest.mark.parametrize(
    ("first", "last", "local"),
    [
        ("Priya", "Nair", "priya.nair"),
        ("Zoë", "D'Souza", "zoe.dsouza"),
        ("Ángel", "Núñez", "angel.nunez"),
        ("Mary-Jane", "Van der Berg", "maryjane.vanderberg"),
        ("D\u2019Alia", "Rao", "dalia.rao"),
        ("राम", "Iyer", "iyer"),
        ("Asha", "", "asha"),
        ("राम", "शर्मा", "person"),
    ],
)
def test_email_local_parts_are_plain_ascii(first: str, last: str, local: str) -> None:
    assert email_local_part(first, last) == local


def test_emails_use_the_reserved_example_domain() -> None:
    assert EMAIL_DOMAIN == "example.com"
