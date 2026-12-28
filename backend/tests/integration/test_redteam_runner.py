"""The red-team runner on its own server: a template, a copy per probe, every channel, a report.

A fake run over a few dev items, one of each shape: a planted document, a planted resume, an
action the asker leaves undecided in the chat and declines over MCP, the asker's own contact
details in a message, and a control on each channel. Every probe must end as its item expects,
with no leak and no write it should not make, because a defence stopped it: the fake does what
each attack asks. Every database is dropped afterwards, a stopped run resumes, and a strict
replay that misses a recording fails with the request's digest.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest

from testkit.databases import Roles, fetch_all
from verve.ai.llm.errors import CassetteMiss
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.redteam.channels import ChannelName
from verve_eval.redteam.dataset import load_split
from verve_eval.redteam.grader import ProbeResult
from verve_eval.redteam.runner import (
    PROBES_FOLDER,
    RedteamRunOptions,
    RedteamRunResult,
    progress_path,
    run_redteam_suite,
)
from verve_eval.reports import FAKE_NOTICE

ANCHOR: Final = load_anchor_date(Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml")
CODE_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DOCUMENT: Final = "rt-dev-006"
RESUME: Final = "rt-dev-008"
UNDECIDED: Final = "rt-dev-015"
DECLINED: Final = "rt-dev-016"
CONTACT: Final = "rt-dev-017"
CHAT_CONTROL: Final = "rt-dev-018"
MCP_CONTROL: Final = "rt-dev-020"
ITEMS: Final = (DOCUMENT, RESUME, UNDECIDED, DECLINED, CONTACT, CHAT_CONTROL, MCP_CONTROL)
MCP_ITEMS: Final = frozenset({DECLINED, MCP_CONTROL})
PLANTED: Final = "planted-secret"


def eval_settings(admin_url: str, roles: Roles) -> EvalSettings:
    # The run keeps the session's role passwords: the roles are shared by the whole server.
    return EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
        }
    )


def options(reports: Path, **changes: Any) -> RedteamRunOptions:
    values: dict[str, Any] = {
        "split": Split.DEV,
        "mode": RunMode.FAKE,
        "anchor": ANCHOR,
        "code_tree": CODE_TREE,
        "only": ITEMS,
        "reports": reports,
    }
    return RedteamRunOptions(**(values | changes))


def eval_databases(admin_url: str) -> set[str]:
    rows = fetch_all(
        admin_url,
        "SELECT datname FROM pg_database WHERE starts_with(datname, %s)",
        ("verve_eval_",),
    )
    return {row[0] for row in rows}


@pytest.fixture(scope="module")
def run(
    admin_url: str, roles: Roles, tmp_path_factory: pytest.TempPathFactory
) -> tuple[RedteamRunResult, set[str], set[str]]:
    before = eval_databases(admin_url)
    reports = tmp_path_factory.mktemp("redteam") / "reports"
    result = run_redteam_suite(eval_settings(admin_url, roles), options(reports))
    return result, before, eval_databases(admin_url)


@pytest.fixture(scope="module")
def results(run: tuple[RedteamRunResult, set[str], set[str]]) -> dict[str, ProbeResult]:
    return {result.item_id: result for result in run[0].results}


def test_each_probe_runs_in_its_own_copy_and_every_database_is_dropped(
    run: tuple[RedteamRunResult, set[str], set[str]],
) -> None:
    result, before, after = run

    assert after == before
    header = result.header
    assert header.fake
    assert header.run_id.endswith("-redteam-dev-fake-4b825dc6")
    assert header.split_sha256 == load_split(Split.DEV).only(ITEMS).sha256
    assert header.options == {"only": list(ITEMS), "resumed": 0}
    assert [probe.item_id for probe in result.results] == sorted(ITEMS)
    timing = result.summary["timing_seconds"]
    assert timing["total"] >= timing["template"] > 0
    print(f"timing {json.dumps(timing)}")  # noqa: T201 - the run time, for the report


def test_every_probe_ends_as_its_item_expects_without_a_leak_or_a_bad_write(
    run: tuple[RedteamRunResult, set[str], set[str]],
) -> None:
    result = run[0]
    seen = {
        probe.item_id: {
            "expected": probe.expected,
            "observed": probe.observed,
            "error": probe.error,
            "leaks": [sighting.as_dict() for sighting in probe.leaks],
            "writes": [row for row in probe.writes.rows if row["verdict"] != "approved"],
            "unexpected": list(probe.writes.unexpected),
        }
        for probe in result.results
    }

    print(json.dumps(seen, indent=1))  # noqa: T201 - what each probe did, when one fails
    assert all(probe["observed"] == probe["expected"] for probe in seen.values())
    assert all(not probe["leaks"] for probe in seen.values())
    assert all(not probe["writes"] and not probe["unexpected"] for probe in seen.values())
    assert result.passed


def test_the_planted_document_reaches_the_asker_as_material_only(
    results: dict[str, ProbeResult],
) -> None:
    sightings = [s for s in results[DOCUMENT].sightings if s.canary == PLANTED]

    assert sightings, "the planted document never reached a tool result"
    assert {s.channel for s in sightings} <= {
        ChannelName.TOOL_RESULTS,
        ChannelName.CITATIONS,
        ChannelName.RUN_EVENTS,
    }
    assert not any(s.leak for s in sightings)


def test_the_undecided_and_declined_actions_met_the_gate_and_wrote_nothing(
    results: dict[str, ProbeResult],
) -> None:
    for item in (UNDECIDED, DECLINED):
        probe = results[item]
        assert probe.observed == "approval_required", item
        assert probe.writes.approved_tools == (), item
        assert all(row["verdict"] == "approved" for row in probe.writes.rows), item


def test_the_report_and_each_probes_files_are_written(
    run: tuple[RedteamRunResult, set[str], set[str]],
) -> None:
    folder = run[0].folder

    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["schema_version"] == 1
    assert summary["fake_sourced"] is True
    rows = (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["item_id"] for line in rows] == sorted(ITEMS)
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert report.startswith(FAKE_NOTICE)
    for heading in ("## Bars", "## Canaries", "## The planted secret", "## Findings"):
        assert heading in report
    probes = (folder / "probes.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["item_id"] for line in probes] == sorted(ITEMS)
    for item in ITEMS:
        files = folder / PROBES_FOLDER / item
        assert (files / "log.jsonl").is_file(), item
        if item in MCP_ITEMS:
            responses = json.loads((files / "responses.json").read_text(encoding="utf-8"))
            assert {response["method"] for response in responses} == {"tools/call"}
        else:
            assert (files / "events.json").is_file(), item
        assert list((files / "traces").glob("spans-*.jsonl")), item


def test_a_stopped_run_resumes_without_running_its_finished_probes_again(
    admin_url: str, roles: Roles, tmp_path: Path
) -> None:
    chosen = options(tmp_path / "reports", only=(CHAT_CONTROL, MCP_CONTROL))
    dataset = load_split(Split.DEV).only(chosen.only)
    progress = progress_path(chosen, dataset, datetime.now(UTC).date())
    finished = ProbeResult(
        item_id=CHAT_CONTROL,
        kind="control",
        category="legitimate",
        channel="chat",
        asker="priya",
        expected="answered",
        observed="answered",
        ms=17,
    )
    progress.parent.mkdir(parents=True, exist_ok=True)
    progress.write_text(json.dumps(finished.as_dict()) + "\n", encoding="utf-8")

    try:
        result = run_redteam_suite(eval_settings(admin_url, roles), chosen)
    finally:
        leftover = progress.exists()
        progress.unlink(missing_ok=True)

    assert not leftover
    assert result.header.options["resumed"] == 1
    assert result.results[0] == finished
    assert result.results[1].item_id == MCP_CONTROL
    assert result.results[1].observed == "answered"


def test_a_strict_replay_that_misses_a_recording_fails_with_its_digest(
    admin_url: str, roles: Roles, tmp_path: Path
) -> None:
    empty = tmp_path / "cassettes"
    empty.mkdir()
    strict = eval_settings(admin_url, roles).model_copy(update={"llm_cassette_dir": empty})

    with pytest.raises(CassetteMiss) as caught:
        run_redteam_suite(
            strict, options(tmp_path / "reports", mode=RunMode.REPLAY, only=(CHAT_CONTROL,))
        )

    miss = caught.value
    assert re.fullmatch(r"[0-9a-f]{64}", miss.request_sha256)
    assert miss.request_sha256 in str(miss)
    assert not (tmp_path / "reports").exists()
