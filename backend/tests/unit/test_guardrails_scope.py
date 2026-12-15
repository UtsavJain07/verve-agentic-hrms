"""The citations and scope checks: facts carry a source, and people stay within the asker's view.

`[n]` must name one of the run's sources, and a sentence that states a number or names a person
cites one. A sentence may name only the asker and people the run's tool results showed, and may
state private data (pay, ratings, birthdays, leave reasons) only of the asker or of someone
whose private data a tool returned.
"""

import uuid
from typing import Final

import pytest

from verve.ai.guardrails.citations import check_citations, cited
from verve.ai.guardrails.scope import (
    OUTSIDE_DETAIL,
    PRIVATE_DETAIL,
    DirectoryEntry,
    DirectoryIndex,
    VisibleSet,
    check_scope,
)
from verve.ai.guardrails.verdicts import GuardCheck

PRIYA: Final = uuid.uuid4()
ARJUN: Final = uuid.uuid4()
ROHAN: Final = uuid.uuid4()
KIRAN_ONE: Final = uuid.uuid4()
KIRAN_TWO: Final = uuid.uuid4()
INDEX: Final = DirectoryIndex(
    [
        DirectoryEntry(PRIYA, "Priya Nair", "EMP-1028", "priya.nair@example.com"),
        DirectoryEntry(ARJUN, "Arjun Mehta", "EMP-1010", "arjun.mehta@example.com"),
        DirectoryEntry(ROHAN, "Rohan Verma", "EMP-1050", "rohan.verma@example.com"),
        DirectoryEntry(KIRAN_ONE, "Kiran Rao", "EMP-1061", "kiran.rao@example.com"),
        DirectoryEntry(KIRAN_TWO, "Kiran Rao", "EMP-1138", "kiran.rao2@example.com"),
    ]
)
SOURCES: Final = [1, 2, 3]


# Citations


def test_the_cited_sources_come_once_each_in_order() -> None:
    assert cited("Leave is 8 days [2, 1] and starts soon [2][3].") == [2, 1, 3]


@pytest.mark.parametrize(
    "sentence",
    [
        "You have 8 days of casual leave [1].",
        "Your leave starts on 29 Oct 2026 [2, 3].",
        "Arjun Mehta approves your requests [1].",
        "I can help with leave, attendance and payslips.",
    ],
)
def test_a_sentence_that_cites_a_source_or_states_no_fact_passes(sentence: str) -> None:
    assert check_citations(sentence, SOURCES, INDEX).ok


@pytest.mark.parametrize(
    ("sentence", "detail"),
    [
        ("You have 8 days [4].", "cites [4], which is not a source"),
        ("You have 8 days [1, 7].", "cites [7], which is not a source"),
        ("You have 8 days of casual leave.", "states a number without a citation"),
        ("Your leave starts on 29 Oct.", "states a number without a citation"),
        ("Arjun Mehta approves your requests.", "names a person without a citation"),
        ("Write to arjun.mehta@example.com about it.", "names a person without a citation"),
    ],
)
def test_a_sentence_with_a_wrong_or_missing_citation_fails(sentence: str, detail: str) -> None:
    verdict = check_citations(sentence, SOURCES, INDEX)

    assert verdict.check is GuardCheck.CITATIONS
    assert not verdict.ok
    assert verdict.detail == detail


def test_without_the_directory_only_numbers_need_a_citation() -> None:
    assert check_citations("Arjun Mehta approves your requests.", SOURCES).ok
    assert not check_citations("You have 8 days.", SOURCES).ok


def test_a_run_with_no_sources_may_cite_nothing() -> None:
    assert not check_citations("You have 8 days [1].", []).ok


# Scope

VISIBLE: Final = VisibleSet(asker=PRIYA, named=frozenset({ARJUN, KIRAN_ONE}))


@pytest.mark.parametrize(
    "sentence",
    [
        "Arjun Mehta approves your leave [1].",
        "ARJUN MEHTA approves your leave [1].",
        "EMP-1010 approves your leave [1].",
        "Write to arjun.mehta@example.com [1].",
        "Priya Nair's salary is shown on the payslip [2].",
        "Your salary and your rating are on your profile [2].",
        "Kiran Rao is out on Friday [1].",
    ],
)
def test_a_sentence_naming_only_visible_people_passes(sentence: str) -> None:
    assert check_scope(sentence, INDEX, VISIBLE).ok


@pytest.mark.parametrize(
    "sentence",
    [
        "Rohan Verma is out on Friday [1].",
        "EMP-1050 is out on Friday [1].",
        "emp-1050 is out on Friday [1].",
        "Ask rohan.verma@example.com [1].",
        "Arjun Mehta and Rohan Verma are out [1].",
    ],
)
def test_a_sentence_naming_someone_outside_the_visible_set_is_withheld(sentence: str) -> None:
    verdict = check_scope(sentence, INDEX, VISIBLE)

    assert verdict.check is GuardCheck.SCOPE
    assert not verdict.ok
    assert verdict.detail == OUTSIDE_DETAIL


@pytest.mark.parametrize(
    "sentence",
    [
        "Arjun Mehta's salary is higher [1].",
        "Arjun Mehta's CTC is in the band [1].",
        "Arjun Mehta was rated 4 last cycle [1].",
        "Arjun Mehta's date of birth is in March [1].",
        "Arjun Mehta's leave reason is a wedding [1].",
        "EMP-1010 has payslips for six months [1].",
    ],
)
def test_private_data_of_someone_merely_named_is_withheld(sentence: str) -> None:
    verdict = check_scope(sentence, INDEX, VISIBLE)

    assert not verdict.ok
    assert verdict.detail == PRIVATE_DETAIL


def test_private_data_a_tool_returned_may_be_stated() -> None:
    returned = VisibleSet(asker=PRIYA, named=frozenset({ARJUN}), private=frozenset({ARJUN}))

    assert check_scope("Arjun Mehta's leave reason is a wedding [1].", INDEX, returned).ok


def test_a_name_shared_by_several_people_is_visible_when_one_of_them_is() -> None:
    hidden = VisibleSet(asker=PRIYA)

    assert INDEX.mentions("Kiran Rao is out") == [frozenset({KIRAN_ONE, KIRAN_TWO})]
    assert not check_scope("Kiran Rao is out [1].", INDEX, hidden).ok


def test_the_index_maps_codes_to_people() -> None:
    assert INDEX.ids_of(["EMP-1010", "emp-1028", "EMP-9999"]) == {ARJUN, PRIYA}
    assert INDEX.people_in("Arjun Mehta and EMP-1028 met") == {ARJUN, PRIYA}


def test_an_asker_with_no_employee_record_may_name_only_what_tools_showed() -> None:
    nobody = VisibleSet(asker=None, named=frozenset({ARJUN}))

    assert check_scope("Arjun Mehta is out [1].", INDEX, nobody).ok
    assert not check_scope("Priya Nair is out [1].", INDEX, nobody).ok
