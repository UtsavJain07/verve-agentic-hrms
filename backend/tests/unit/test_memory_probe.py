"""The memory probe's measurements and its inputs."""

import json
import resource
from datetime import date
from pathlib import Path

import pytest

from verve.core.config import Settings
from verve.ops.memory_probe import (
    MEMORY_LIMIT_MIB,
    MemoryReport,
    ProbeError,
    cgroup_peak_mib,
    leave_end,
    load_questions,
    monday_after,
    peak_rss_mib,
    run_probe,
    server_sent_events,
)


def test_peaks_are_read_in_mebibytes() -> None:
    own = peak_rss_mib(resource.RUSAGE_SELF)

    # The test runner itself holds tens of MiB, never tens of GiB.
    assert 10 < own < 10_000
    assert peak_rss_mib(resource.RUSAGE_CHILDREN) >= 0


def test_a_control_groups_peak_is_read_where_the_system_tells_one(tmp_path: Path) -> None:
    peak = tmp_path / "memory.peak"
    peak.write_text(f"{300 * 1024 * 1024}\n", encoding="ascii")

    assert cgroup_peak_mib(peak) == 300.0
    assert cgroup_peak_mib(tmp_path / "missing") is None
    peak.write_text("max\n", encoding="ascii")
    assert cgroup_peak_mib(peak) is None


@pytest.mark.parametrize(
    "content",
    [
        ["How many days?", "Who approves it?"],
        [{"question": "How many days?"}, {"question": "Who approves it?", "asker": "priya"}],
    ],
)
def test_questions_are_a_json_list_of_strings_or_of_objects_with_one(
    content: list[object], tmp_path: Path
) -> None:
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(content), encoding="utf-8")

    assert load_questions(path) == ["How many days?", "Who approves it?"]


@pytest.mark.parametrize("content", [{"question": "x"}, [], [""], [3], [{"asker": "priya"}]])
def test_anything_else_is_refused(content: object, tmp_path: Path) -> None:
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(content), encoding="utf-8")

    with pytest.raises(ValueError, match="must hold a JSON list of questions"):
        load_questions(path)


def test_the_report_passes_only_with_every_answer_and_the_action_within_the_limit() -> None:
    def made(
        answered: int,
        peak: float,
        outcome: str | None = "executed",
        analytics: str = "answered",
        mcp: str | None = "executed",
    ) -> MemoryReport:
        return MemoryReport(
            peak_rss_mib=peak,
            children_peak_rss_mib=50.0,
            cgroup_peak_mib=None,
            questions=5,
            answers_completed=answered,
            answers_abstained=0,
            chunks=4,
            copilot_outcome=outcome,
            analytics_status=analytics,
            mcp_status=mcp,
        )

    assert made(5, MEMORY_LIMIT_MIB - 50.0).ok
    assert not made(5, MEMORY_LIMIT_MIB - 49.9).ok
    assert not made(4, 100.0).ok
    # The assistant's turn must end with its action carried out.
    assert not made(5, 100.0, "rejected").ok
    assert not made(5, 100.0, None).ok
    # And Ask your data must answer: its SQL ran.
    assert not made(5, 100.0, analytics="rejected").ok
    assert not made(5, 100.0, analytics="degraded").ok
    # And the leave asked for over MCP must be filed.
    assert not made(5, 100.0, mcp="rejected").ok
    assert not made(5, 100.0, mcp=None).ok
    assert made(5, 100.0).as_dict()["ok"] is True
    assert made(5, 100.0).as_dict()["copilot_outcome"] == "executed"
    assert made(5, 100.0).as_dict()["analytics_status"] == "answered"
    assert made(5, 100.0).as_dict()["mcp_status"] == "executed"


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (date(2026, 10, 30), date(2026, 11, 2)),
        (date(2026, 11, 1), date(2026, 11, 2)),
        (date(2026, 11, 2), date(2026, 11, 9)),
    ],
    ids=["friday", "sunday", "monday"],
)
def test_the_mcp_leave_starts_the_first_monday_after_the_assistants(
    day: date, monday: date
) -> None:
    assert monday_after(day) == monday


def test_the_assistants_leave_ends_on_its_proposed_last_day() -> None:
    cards = [
        {"tool": "get_leave_balances", "args": {}},
        {"tool": "request_leave", "args": {"start_date": "2026-10-29", "end_date": "2026-10-30"}},
    ]

    assert leave_end(cards) == date(2026, 10, 30)
    assert leave_end(cards[:1]) is None
    assert leave_end([]) is None


def test_an_answers_stream_is_read_event_by_event_and_its_pings_are_skipped() -> None:
    body = (
        'event: retrieval\r\nid: 1\r\ndata: {"mode": "hybrid_reranked"}\r\n\r\n'
        ": ping\r\n\r\n"
        'event: answer.delta\nid: 2\ndata: {"text": "One"}\ndata: {"text": "two"}\n\n'
        'event: answer.completed\nid: 3\ndata: {"abstained": false}\n\n'
    )

    assert server_sent_events(body) == [
        ("retrieval", '{"mode": "hybrid_reranked"}'),
        ("answer.delta", '{"text": "One"}\n{"text": "two"}'),
        ("answer.completed", '{"abstained": false}'),
    ]


async def test_without_a_database_the_probe_stops_at_its_first_step(tmp_path: Path) -> None:
    document, questions = tmp_path / "policy.md", tmp_path / "questions.json"
    document.write_text("# Volunteering leave\n", encoding="utf-8")
    questions.write_text(json.dumps(["One?", "Two?"]), encoding="utf-8")

    with pytest.raises(ProbeError, match=r"^The probe's persona sign-in failed with HTTP 503\.$"):
        await run_probe(Settings(_env_file=None), document=document, questions=questions)
