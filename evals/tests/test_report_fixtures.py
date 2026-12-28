"""The report fixtures: schema-1 runs of every suite, the current ones and two older ones each."""

import hashlib
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Final

import pytest

from verve.ai.quality.reports import ReportSummary
from verve_eval.rag.runner import RunMode
from verve_eval.reports import FAKE_NOTICE, MARKDOWN_FILE, RESULTS_FILE, SUMMARY_FILE, read_run
from verve_eval.verify import aggregate

FIXTURES: Final = Path(__file__).resolve().parent / "fixtures" / "reports"
HISTORY: Final = FIXTURES / "history"
ANCHOR: Final = date(2026, 10, 26)
SUITES: Final = ("agent", "judge", "rag", "redteam", "screening", "text2sql")
FILES: Final = {SUMMARY_FILE, RESULTS_FILE, MARKDOWN_FILE}
CURRENT: Final = sorted(path for path in FIXTURES.iterdir() if path.is_dir() and path != HISTORY)
OLDER: Final = sorted(path for path in HISTORY.iterdir() if path.is_dir())
EVERY: Final = CURRENT + OLDER
ADDRESS: Final = re.compile(r"[\w.+-]+@([\w-]+\.)+[\w-]+")
# Spelt in two parts, so a grep for a token followed by anything but "…" passes this line.
TOKEN: Final = re.compile("vrv_pat" + "_(?!…)")


def summary_of(folder: Path) -> ReportSummary:
    summary, _ = read_run(folder)
    return summary


def test_each_suite_has_one_current_run_and_two_older_ones() -> None:
    assert sorted(summary_of(folder).suite for folder in CURRENT) == list(SUITES)
    assert Counter(summary_of(folder).suite for folder in OLDER) == dict.fromkeys(SUITES, 2)


@pytest.mark.parametrize("folder", EVERY, ids=lambda folder: folder.name)
def test_a_fixture_is_a_fake_schema_one_run(folder: Path) -> None:
    summary, rows = read_run(folder)
    assert {path.name for path in folder.iterdir()} == FILES
    assert summary.run_id == folder.name
    assert summary.mode is RunMode.FAKE
    assert summary.fake_sourced
    assert not summary.headline
    assert summary.complete
    assert summary.started_at < summary.finished_at
    digest = hashlib.sha256((folder / RESULTS_FILE).read_bytes()).hexdigest()
    assert digest == summary.results_sha256
    assert len({(row.item_id, row.trial) for row in rows}) == len(rows)


@pytest.mark.parametrize("folder", EVERY, ids=lambda folder: folder.name)
def test_the_rows_give_the_stated_metrics(folder: Path) -> None:
    summary, rows = read_run(folder)
    stated = {metric.name: (metric.value, metric.low, metric.high) for metric in summary.metrics}
    again = {
        metric.name: (metric.value, metric.low, metric.high) for metric in aggregate(summary, rows)
    }
    assert again == stated


@pytest.mark.parametrize("folder", EVERY, ids=lambda folder: folder.name)
def test_the_report_carries_the_fake_notice_and_the_summary_times(folder: Path) -> None:
    summary = summary_of(folder)
    lines = (folder / MARKDOWN_FILE).read_text(encoding="utf-8").split("\n")
    assert lines[0] == FAKE_NOTICE
    assert f"| started | {summary.started_at.isoformat()} |" in lines
    assert f"| finished | {summary.finished_at.isoformat()} |" in lines


def test_older_runs_are_dated_before_the_anchor_and_current_ones_after() -> None:
    assert all(summary_of(folder).finished_at.date() < ANCHOR for folder in OLDER)
    assert all(summary_of(folder).started_at.date() > ANCHOR for folder in CURRENT)


def test_a_suites_runs_name_different_trees() -> None:
    trees = Counter(summary_of(folder).provenance.code_tree for folder in EVERY)
    assert set(trees.values()) == {1}


@pytest.mark.parametrize("folder", EVERY, ids=lambda folder: folder.name)
def test_the_files_end_with_one_newline_and_hold_no_real_address_or_token(folder: Path) -> None:
    for name in sorted(FILES):
        text = (folder / name).read_text(encoding="utf-8")
        assert text.endswith("\n")
        assert not text.endswith("\n\n")
        assert {match.group(0).rsplit("@", 1)[1] for match in ADDRESS.finditer(text)} <= {
            "example.com"
        }
        assert TOKEN.search(text) is None
