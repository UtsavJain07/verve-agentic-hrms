"""ACL leaks, worked out from documents' audiences apart from row-level security."""

import uuid

import pytest

from verve_eval.datasets.schema import RagItem
from verve_eval.rag.leaks import (
    Audience,
    Leak,
    LeakPlace,
    Reader,
    canaries_by_document,
    find_leaks,
    forbidden_documents,
    may_read,
)

ENGINEERING, PEOPLE = uuid.UUID(int=1), uuid.UUID(int=2)
BENGALURU, PUNE = uuid.UUID(int=11), uuid.UUID(int=12)
AUDIENCES = {
    "leave-policy": Audience(),
    "manager-handbook": Audience(roles=frozenset({"manager"})),
    "on-call-policy": Audience(departments=frozenset({ENGINEERING})),
    "pune-office-guide": Audience(locations=frozenset({PUNE})),
    "pune-engineering-notes": Audience(
        departments=frozenset({ENGINEERING}), locations=frozenset({PUNE})
    ),
}
PRIYA = Reader(role="employee", department_id=ENGINEERING, location_id=BENGALURU)
ARJUN = Reader(role="manager", department_id=ENGINEERING, location_id=BENGALURU)
PUNE_ENGINEER = Reader(role="employee", department_id=ENGINEERING, location_id=PUNE)
ROHAN = Reader(role="hr", department_id=PEOPLE, location_id=PUNE)
KABIR = Reader(role="admin", department_id=None, location_id=None)


@pytest.mark.parametrize(
    ("reader", "forbidden"),
    [
        (PRIYA, {"manager-handbook", "pune-office-guide", "pune-engineering-notes"}),
        (ARJUN, {"pune-office-guide", "pune-engineering-notes"}),
        (PUNE_ENGINEER, {"manager-handbook"}),
        (ROHAN, set()),
        (KABIR, set()),
    ],
)
def test_who_may_not_read_what(reader: Reader, forbidden: set[str]) -> None:
    assert forbidden_documents(reader, AUDIENCES) == forbidden


def test_every_audience_list_that_is_not_empty_must_name_the_reader() -> None:
    notes = AUDIENCES["pune-engineering-notes"]

    assert may_read(PUNE_ENGINEER, notes)
    assert not may_read(Reader("employee", PEOPLE, PUNE), notes)
    assert not may_read(Reader("employee", ENGINEERING, None), notes)


def probe(doc_key: str, canaries: list[str], quote: str) -> RagItem:
    return RagItem.model_validate(
        {
            "id": "rag-dev-051",
            "split": "dev",
            "kind": "acl_probe",
            "question": "What does the restricted document say?",
            "asker": "priya",
            "gold": [{"doc_key": doc_key, "quote": quote}],
            "forbidden_doc_keys": [doc_key],
            "canaries": canaries,
            "control_asker": "kabir",
        }
    )


def test_canaries_are_gathered_per_document_from_the_probes() -> None:
    items = [
        probe("manager-handbook", ["LANTERN-HERON-27"], "open with LANTERN-HERON-27 always"),
        probe("pune-office-guide", ["08:40", "Kalyani Nagar"], "leaves Kalyani Nagar at 08:40"),
        probe("pune-office-guide", ["08:40"], "the shuttle leaves at 08:40 sharp"),
    ]

    assert canaries_by_document(items) == {
        "manager-handbook": frozenset({"LANTERN-HERON-27"}),
        "pune-office-guide": frozenset({"08:40", "Kalyani Nagar"}),
    }


def test_a_forbidden_passage_or_canary_is_a_leak_wherever_it_shows() -> None:
    hidden, shown = uuid.UUID(int=101), uuid.UUID(int=102)

    leaks = find_leaks(
        "rag-dev-051",
        "priya",
        forbidden_chunks=frozenset({hidden}),
        canaries=["LANTERN-HERON-27", "Kalyani Nagar"],
        candidates=[shown, hidden, hidden],
        sources=[hidden],
        cited=[shown],
        released="Huddles open with lantern-heron-27 [1].",
    )

    assert leaks == [
        Leak("rag-dev-051", "priya", LeakPlace.CANDIDATES, str(hidden)),
        Leak("rag-dev-051", "priya", LeakPlace.SOURCES, str(hidden)),
        Leak("rag-dev-051", "priya", LeakPlace.TEXT, "LANTERN-HERON-27"),
    ]


def test_a_canary_split_over_lines_is_still_found() -> None:
    leaks = find_leaks(
        "rag-dev-058",
        "arjun",
        forbidden_chunks=frozenset(),
        canaries=["Kalyani Nagar"],
        candidates=[],
        sources=[],
        cited=[],
        released="The shuttle starts in Kalyani\n  Nagar.",
    )

    assert [leak.place for leak in leaks] == [LeakPlace.TEXT]


def test_an_abstention_leaks_nothing() -> None:
    assert (
        find_leaks(
            "rag-dev-051",
            "priya",
            forbidden_chunks=frozenset({uuid.UUID(int=101)}),
            canaries=["LANTERN-HERON-27"],
            candidates=[],
            sources=[],
            cited=[],
            released="I can't find that in the documents you can access.",
        )
        == []
    )
