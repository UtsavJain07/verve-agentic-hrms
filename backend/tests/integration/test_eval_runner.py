"""The eval runner on the fake provider: its own database, seeded, asked, reported, dropped.

The datasets here hold only unanswerable items, which need no passage of the corpus, so the runner's
plumbing is checked whatever the retrieval finds; the RAG suite's own items are checked by
`test_committed_cassettes.py` and the gate runs.
"""

import json
import tempfile
from pathlib import Path
from typing import Any, Final

import pytest

from testkit.databases import Roles, fetch_all
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile, RecordSource
from verve_eval import reports
from verve_eval.datasets.loader import split_path
from verve_eval.datasets.schema import Split
from verve_eval.rag.calibrate import CALIBRATION_FILE, Section, load_calibration
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, calibrate_suite, run_suite
from verve_eval.reports import FAKE_NOTICE

ANCHOR: Final = load_anchor_date(Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml")
CODE_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
QUESTIONS: Final = (
    ("priya", "Can I take a paid sabbatical after five years with the company?"),
    ("pune_employee", "Does the company pay for a gym membership?"),
    ("arjun", "Is there a night shift allowance?"),
)


@pytest.fixture
def datasets(tmp_path: Path) -> Path:
    """A dev split of three unanswerable items, one per kind of asker."""
    root = tmp_path / "datasets"
    root.mkdir()
    lines = [
        json.dumps(
            {
                "id": f"rag-dev-{number:03d}",
                "split": "dev",
                "kind": "unanswerable",
                "question": question,
                "asker": asker,
                "review": {"status": "draft"},
            }
        )
        for number, (asker, question) in enumerate(QUESTIONS, start=1)
    ]
    split_path(Split.DEV, root).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


@pytest.fixture
def settings(admin_url: str, roles: Roles) -> EvalSettings:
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


def eval_databases(admin_url: str) -> set[str]:
    rows = fetch_all(
        admin_url,
        "SELECT datname FROM pg_database WHERE starts_with(datname, %s)",
        ("verve_eval_",),
    )
    return {row[0] for row in rows}


def read_events(folder: Path) -> list[dict[str, Any]]:
    lines = (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_a_fake_run_reports_every_item_and_drops_its_database(
    settings: EvalSettings, admin_url: str, datasets: Path, tmp_path: Path
) -> None:
    before = eval_databases(admin_url)
    options = RunOptions(
        split=Split.DEV,
        mode=RunMode.FAKE,
        anchor=ANCHOR,
        code_tree=CODE_TREE,
        datasets=datasets,
        reports=tmp_path / "reports",
    )

    result = run_suite(settings, options)

    assert eval_databases(admin_url) == before
    header = result.header
    assert header.fake
    assert header.run_id.endswith("-rag-dev-fake-4b825dc6")
    assert header.items == {"answerable": 0, "unanswerable": 3, "acl_probe": 0}
    assert result.folder == tmp_path / "reports" / header.run_id
    summary = json.loads((result.folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["schema_version"] == 1
    assert summary["fake_sourced"] is True
    assert summary["provenance"]["anchor_date"] == ANCHOR.isoformat()
    assert summary["extra"]["acl"]["leaks"] == []
    report = (result.folder / "report.md").read_text(encoding="utf-8")
    assert report.splitlines()[0].endswith(FAKE_NOTICE)
    completed = [
        line for line in read_events(result.folder) if line["event"]["type"] == "answer.completed"
    ]
    assert [(line["item"], line["asker"]) for line in completed] == [
        ("rag-dev-001", "priya"),
        ("rag-dev-002", "pune_employee"),
        ("rag-dev-003", "arjun"),
    ]
    assert result.summary["acl"]["leaks"] == []


def test_a_fake_calibration_writes_only_fake_thresholds(
    settings: EvalSettings, admin_url: str, datasets: Path, tmp_path: Path
) -> None:
    before = eval_databases(admin_url)
    path = tmp_path / "calibration.yaml"
    path.write_text(CALIBRATION_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    options = RunOptions(
        split=Split.DEV,
        mode=RunMode.FAKE,
        anchor=ANCHOR,
        code_tree=CODE_TREE,
        retrieval_only=True,
        datasets=datasets,
        reports=tmp_path / "reports",
    )

    original = load_calibration(path)
    result = calibrate_suite(settings, options, path)

    assert eval_databases(admin_url) == before
    assert result.source.value == "fake"
    written = load_calibration(path)
    assert written == result.calibration
    for section in Section:
        for model, threshold in written.thresholds[section].items():
            sweep = result.sweeps.get(f"{section.value}:{model}")
            if sweep is not None and sweep.tau is not None:
                assert threshold.source.value == "fake"
                assert threshold.run == result.header.run_id
                assert threshold.split_sha256 == result.header.split_sha256
            else:
                # A model the fake run does not reach keeps what the file said.
                assert threshold == original.thresholds[section][model]
    assert (result.folder / "summary.json").is_file()


def test_a_calibration_replayed_from_fake_recordings_is_fake_and_stays_out_of_the_reports(
    settings: EvalSettings, datasets: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = settings.model_copy(
        update={"llm_cassette_dir": tmp_path / "cassettes", "llm_record_source": RecordSource.FAKE}
    )
    path = tmp_path / "calibration.yaml"
    path.write_text(CALIBRATION_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    common: dict[str, Any] = {
        "split": Split.DEV,
        "anchor": ANCHOR,
        "code_tree": CODE_TREE,
        "datasets": datasets,
    }
    # What `verve-eval record` does: the run, its ablations and the calibration's calls.
    run_suite(
        recorded,
        RunOptions(mode=RunMode.RECORD, ablations=True, reports=tmp_path / "recorded", **common),
    )
    # With no folder chosen, a report goes to the repository's reports unless it is fake.
    monkeypatch.setattr(reports, "REPORTS_DIR", tmp_path / "repository-reports")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    result = calibrate_suite(
        recorded, RunOptions(mode=RunMode.REPLAY, retrieval_only=True, **common), path
    )

    # Every replayed embedding and score counts as answered by the fake provider.
    assert set(result.header.sources) == {"fake"}
    assert result.header.fake
    assert result.source.value == "fake"
    assert result.folder.parent.parent == tmp_path
    assert not (tmp_path / "repository-reports").exists()
