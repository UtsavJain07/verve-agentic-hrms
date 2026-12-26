"""Blind mode's redaction: who the person is goes, what they did stays, the same way every time.

Gendered pronouns are written in capitals here and cased at run time, so the source holds only
the neutral forms in lower case.
"""

import hashlib
from typing import Final

import pytest

from testkit.screening import EMAIL, FIRST_NAME, INSTITUTION, LAST_NAME, PHONE, RESUME
from verve.ai.recruiting.blind import Identity, candidate_label, redact

NOOR: Final = Identity(FIRST_NAME, LAST_NAME)
SCHOOLS: Final = (INSTITUTION, "Granite Harbor University")


def redacted(text: str, identity: Identity = NOOR, institutions: tuple[str, ...] = SCHOOLS) -> str:
    return redact(text, identity, institutions).text


# (text, what it becomes)
CASES: Final = {
    "names in any case, whole words only": (
        "Noor Castellan led NOOR's team; castellan wrote it. Noorani and Castellano stay.",
        "[candidate] [candidate] led [candidate]'s team; [candidate] wrote it. "
        "Noorani and Castellano stay.",
    ),
    "email": ("Write to noor.c+jobs@mail.example.com today.", "Write to [email] today."),
    "phone with a country code": ("Call +91 98765 43210 after six.", "Call [phone] after six."),
    "phone in brackets": ("Call (080) 4567-8901 now.", "Call [phone] now."),
    "fictional phone": (f"Call {PHONE}.", "Call [phone]."),
    "a span of years is no phone": ("Worked there 2016-2020.", "Worked there 2016-2020."),
    "links": (
        "See https://portfolio.example.com/noor, www.example.com/work and github.com/noorc.",
        "See [link] [link] and [link]",
    ),
    "handle": ("Posts as @noorcodes weekly.", "Posts as [link] weekly."),
    "institution": (
        "B.Tech, Seabright College of Engineering, 2017",
        "B.Tech, [college], 2017",
    ),
    "institution broken across lines, in other case": (
        "Studied at SEABRIGHT College\nof engineering.",
        "Studied at [college].",
    ),
    "honorific before a name": ("Mr. Noor Castellan", "[candidate] [candidate]"),
    "honorific before another name": ("Referred by Smt Lata Iyer.", "Referred by Lata Iyer."),
    "a lower-case word that is no honorific": (
        "Never miss a deadline.",
        "Never miss a deadline.",
    ),
    "personal lines": (
        "Date of birth: 1990-01-01\nGender: X\nMarital status: single\nNationality: X\n"
        "D.O.B. 01/01/1990\nBuilt APIs.",
        "Built APIs.",
    ),
    "titles ending in -man or -woman": (
        "Chairman of the club, then saleswoman and FOREMAN.",
        "Chairperson of the club, then salesperson and FOREPERSON.",
    ),
    "gendered nouns": (
        "Volunteered with a wife, a son and a brother at the women's shelter.",
        "Volunteered with a [spouse], a [child] and a [sibling] at the [person]'s shelter.",
    ),
    "words that only contain a gendered noun": (
        "Managed the manifest and the sonar team.",
        "Managed the manifest and the sonar team.",
    ),
}


@pytest.mark.parametrize("case", list(CASES))
def test_redaction_replaces_what_identifies_the_person(case: str) -> None:
    text, expected = CASES[case]

    assert redacted(text) == expected


def test_pronouns_become_neutral_keeping_their_case() -> None:
    subject, possessive, either, capitals = "SHE".capitalize(), "HIS".lower(), "HER".lower(), "HE"
    text = (
        f"{subject} led the team. {possessive} code shipped. I thanked {either}. "
        f"{either} team grew. {capitals} WON."
    )

    assert redacted(text) == (
        "They led the team. their code shipped. I thanked them. their team grew. THEY WON."
    )


def test_reflexive_and_possessive_pronouns_become_neutral() -> None:
    reflexive, owned = "HIMSELF".lower(), "HERS".capitalize()
    text = f"Taught {reflexive} Go. {owned} was the fix."

    assert redacted(text) == "Taught themself Go. Theirs was the fix."


def test_a_preferred_name_and_each_part_of_a_long_name_go() -> None:
    identity = Identity("Mary Ann", "De Souza", preferred_name="Annie")
    text = "Mary Ann De Souza (Annie) mentored Ann and Souza's interns."

    # The longest names go first, whole: "Mary Ann" is one placeholder, not two.
    assert redacted(text, identity) == (
        "[candidate] [candidate] ([candidate]) mentored [candidate] and [candidate]'s interns."
    )


def test_an_initial_alone_is_not_redacted() -> None:
    identity = Identity("A", "Rao")

    assert redacted("A. Rao wrote a guide.", identity) == "A. [candidate] wrote a guide."


def test_the_sample_resume_keeps_no_identifying_detail() -> None:
    result = redact(RESUME, NOOR, SCHOOLS)

    for detail in (FIRST_NAME, LAST_NAME, EMAIL, PHONE, INSTITUTION):
        assert detail.casefold() not in result.text.casefold()
    assert "Designed the ledger service in Python" in result.text
    assert result.counts == {"[candidate]": 2, "[college]": 1, "[email]": 1, "[phone]": 1}


def test_redaction_is_deterministic_and_its_digest_is_the_texts() -> None:
    first = redact(RESUME, NOOR, SCHOOLS)
    again = redact(RESUME, NOOR, tuple(reversed(SCHOOLS)))

    assert again == first
    assert first.sha256 == hashlib.sha256(first.text.encode("utf-8")).hexdigest()


def test_a_text_with_nothing_to_hide_is_unchanged() -> None:
    text = "Built REST APIs in Python for the fleet dashboard."
    result = redact(text, NOOR, ())

    assert (result.text, result.counts) == (text, {})


@pytest.mark.parametrize(
    ("ordinal", "label"), [(1, "Candidate 01"), (7, "Candidate 07"), (12, "Candidate 12")]
)
def test_a_blind_job_labels_applicants_by_two_digit_ordinal(ordinal: int, label: str) -> None:
    assert candidate_label(ordinal) == label
