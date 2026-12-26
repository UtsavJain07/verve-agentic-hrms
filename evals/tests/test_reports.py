"""An eval run's report: its run id, where it goes, and the notice a fake run carries."""

import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from verve_eval.reports import (
    FAKE_NOTICE,
    REPORTS_DIR,
    RunHeader,
    chosen_root,
    render_markdown,
    report_root,
    write_report,
)

TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def header(**changes: Any) -> RunHeader:
    values: dict[str, Any] = {
        "suite": "rag",
        "split": "dev",
        "dataset_version": 1,
        "split_sha256": "ab" * 32,
        "items": {"answerable": 2, "unanswerable": 1, "acl_probe": 1},
        "mode": "replay",
        "day": date(2026, 12, 13),
        "code_tree": TREE,
        "anchor": date(2026, 10, 26),
        "sources": {"live": 4},
    }
    return RunHeader(**(values | changes))


SUMMARY: dict[str, Any] = {
    "answer_rate": {"value": 0.75, "low": 0.5, "high": 1.0, "n": 4},
    "faithfulness": {"value": None, "low": None, "high": None, "n": 0},
    "acl": {"leaks": []},
    "skipped": 0,
}


def test_the_run_id_names_day_suite_split_mode_and_tree() -> None:
    assert header().run_id == "2026-12-13-rag-dev-replay-4b825dc6"


def test_a_run_is_fake_when_the_fake_provider_answered_any_of_it() -> None:
    assert not header().fake
    assert header(mode="fake", sources={}).fake
    assert header(sources={"live": 3, "fake": 1}).fake
    assert not header(sources={"live": 3, "fake": 0}).fake


def test_the_header_lists_what_was_measured() -> None:
    values = header().as_dict()

    assert values["run_id"] == "2026-12-13-rag-dev-replay-4b825dc6"
    assert values["recording_sources"] == {"live": 4}
    assert values["anchor"] == "2026-10-26"
    assert json.loads(json.dumps(values)) == values


def test_a_report_goes_to_the_folder_chosen() -> None:
    chosen = Path("/elsewhere")

    assert report_root(header(), chosen) == chosen
    assert report_root(header(mode="fake"), chosen) == chosen


def test_a_measured_run_goes_to_the_reports_folder() -> None:
    assert report_root(header(), None) == REPORTS_DIR
    assert REPORTS_DIR.parent.name == "evals"


def test_a_fake_run_goes_to_a_new_temporary_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    first = report_root(header(mode="fake"), None)
    second = report_root(header(mode="fake"), None)

    assert first.parent == tmp_path
    assert first.name.startswith("verve-eval-2026-12-13-rag-dev-fake-4b825dc6-")
    assert first != second


def test_a_fake_run_never_goes_into_the_reports_folder_even_when_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    inside = REPORTS_DIR / "mine"

    assert chosen_root(header(mode="fake"), inside).parent == tmp_path
    assert chosen_root(header(mode="fake"), REPORTS_DIR).parent == tmp_path
    assert chosen_root(header(mode="fake"), tmp_path / "out") == tmp_path / "out"
    assert chosen_root(header(), inside) == inside
    assert chosen_root(header(), None) == REPORTS_DIR


def test_the_report_holds_summary_markdown_and_events(tmp_path: Path) -> None:
    events = [{"item": "rag-dev-001", "event": {"type": "answer.completed"}}]

    folder = write_report(header(), SUMMARY, events, root=tmp_path)

    assert folder == tmp_path / "2026-12-13-rag-dev-replay-4b825dc6"
    assert sorted(path.name for path in folder.iterdir()) == [
        "events.jsonl",
        "report.md",
        "summary.json",
    ]
    document = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert list(document) == ["header", "metrics"]
    assert document["metrics"] == SUMMARY
    lines = (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == events


def test_a_fake_report_carries_the_notice_first(tmp_path: Path) -> None:
    folder = write_report(header(sources={"fake": 4}), SUMMARY, [], root=tmp_path)

    document = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert next(iter(document)) == "notice"
    assert document["notice"] == FAKE_NOTICE
    markdown = (folder / "report.md").read_text(encoding="utf-8")
    assert markdown.splitlines()[0] == FAKE_NOTICE
    assert (folder / "events.jsonl").read_text(encoding="utf-8") == ""


def test_the_markdown_shows_estimates_with_their_intervals() -> None:
    markdown = render_markdown(header(), SUMMARY)

    assert markdown.startswith("# Eval run 2026-12-13-rag-dev-replay-4b825dc6\n")
    assert FAKE_NOTICE not in markdown
    assert "- answer_rate: 0.750 [0.500, 1.000] (n=4)" in markdown
    assert "- faithfulness: n/a (n=0)" in markdown
    assert "- acl:\n  - leaks: 0" in markdown
    assert "- skipped: 0" in markdown
    assert '| recording_sources | {"live": 4} |' in markdown
    assert markdown.endswith("\n")
    assert not markdown.endswith("\n\n")


def test_the_markdown_escapes_pipes_in_cells() -> None:
    markdown = render_markdown(header(options={"label": "a|b"}), {})

    assert '| options | {"label": "a\\|b"} |' in markdown
