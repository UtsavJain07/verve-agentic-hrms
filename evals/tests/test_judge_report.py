"""The judge suite's rows, its agreement from rows, and the standing other suites quote from."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

from verve_eval.datasets.schema import Split
from verve_eval.judge.agreement import agreement
from verve_eval.judge.grading import JudgeOutcome
from verve_eval.judge.items import load_items
from verve_eval.judge.report import (
    BELOW_RULE_NOTE,
    NO_CALIBRATION_NOTE,
    RUBRIC_CHANGED_NOTE,
    judge_record,
    judge_standing,
    pairs_of,
    result_row,
    sections,
)
from verve_eval.judge.schema import JudgeVerdict
from verve_eval.reports import RunHeader

FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"
DIGEST: Final = "ab" * 32


def verdicts_for(split: str) -> dict[str, JudgeVerdict]:
    """A verdict per item that copies its label, then disagrees on every fifth."""
    found: dict[str, JudgeVerdict] = {}
    for index, item in enumerate(load_items("test" if split == "test" else "dev", FIXTURE)):
        if item.label is None:
            continue
        flipped = index % 5 == 0
        found[item.id] = JudgeVerdict(
            correctness="incorrect" if flipped else item.label.correctness,
            grounded=item.label.grounded if not flipped else False,
            unsupported=list(item.label.unsupported) if not flipped else [1],
            reason="copied",
        )
    return found


def header(split: str = "test") -> RunHeader:
    return RunHeader(
        suite="judge",
        split=split,
        dataset_version=1,
        split_sha256="0" * 64,
        items={"rag": 1},
        mode="fake",
        day=date(2026, 12, 25),
        code_tree="1" * 40,
        anchor=date(2026, 10, 26),
        models=[{"tier": "judge", "model": "fake/extractive-v1", "calls": 30}],
    )


def test_agreement_from_rows_equals_agreement_from_items() -> None:
    items = load_items("test", FIXTURE)
    verdicts = verdicts_for("test")
    rows = [
        result_row(item, JudgeOutcome(item_id=item.id, status="judged", verdict=verdicts[item.id]))
        for item in items
    ]

    direct = agreement(items, verdicts, prompt_sha256=DIGEST)
    from_rows = pairs_of(rows)

    assert len(from_rows) == direct.n == 30
    assert [pair.judge_correctness for pair in from_rows] == [
        verdicts[item.id].correctness for item in items
    ]
    first = rows[0].metrics
    assert set(first) == {
        "judge_correctness",
        "judge_grounded",
        "label_correctness",
        "label_grounded",
        "unsupported_both",
        "unsupported_judge_only",
        "unsupported_label_only",
        "repaired",
    }


def test_a_record_quotes_per_measure_and_names_its_calibration() -> None:
    items = load_items("test", FIXTURE)
    verdicts = verdicts_for("test")
    rows = [
        result_row(item, JudgeOutcome(item_id=item.id, status="judged", verdict=verdicts[item.id]))
        for item in items
    ]
    started = datetime(2026, 12, 25, 9, tzinfo=UTC)

    record = judge_record(header(), rows, started_at=started, complete=True, sha256=DIGEST)
    direct = agreement(items, verdicts, prompt_sha256=DIGEST)

    metrics = {metric.name: metric for metric in record.metrics}
    assert metrics["kappa_correctness"].value == round(direct.correctness.value or 0, 4)
    assert metrics["kappa_grounded"].value == round(direct.grounded.value or 0, 4)
    assert record.judge is not None
    assert record.judge.calibration_run_id == header().run_id
    assert record.judge.model == "fake/extractive-v1"
    assert record.extra["prompt_sha256"] == DIGEST
    assert record.extra["confusion"]["correctness"]["counts"] == direct.confusion_correctness
    markdown = sections(record, Split.TEST)[0]
    assert "This run is on judge-test" in markdown
    assert "| correct |" in markdown

    partial = judge_record(header(), rows, started_at=started, complete=False, sha256=DIGEST)
    assert partial.judge is not None
    assert partial.judge.calibration_run_id is None
    assert partial.extra["calibration"] is False


def write_summary(
    root: Path,
    run_id: str,
    *,
    digest: str,
    started: str,
    quotable: dict[str, bool],
    split: str = "test",
    complete: bool = True,
) -> None:
    folder = root / run_id
    folder.mkdir(parents=True)
    summary = {
        "suite": "judge",
        "split": split,
        "run_id": run_id,
        "complete": complete,
        "started_at": started,
        "extra": {"calibration": complete and split == "test", "quotable": quotable},
        "provenance": {"judge": {"prompt_sha256": digest}},
    }
    (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_without_a_calibration_nothing_judged_is_quotable(tmp_path: Path) -> None:
    standing = judge_standing(DIGEST, tmp_path)

    assert standing.calibration_run_id is None
    assert standing.quotable == {"faithfulness": False, "key_point_coverage": False}
    assert set(standing.notes.values()) == {NO_CALIBRATION_NOTE}


def test_a_calibration_with_another_prompt_means_the_rubric_changed(tmp_path: Path) -> None:
    write_summary(
        tmp_path,
        "2026-12-20-judge-test-live-aaaaaaaa",
        digest="cd" * 32,
        started="2026-12-20T09:00:00Z",
        quotable={"correctness": True, "grounded": True},
    )

    standing = judge_standing(DIGEST, tmp_path)

    assert set(standing.notes.values()) == {RUBRIC_CHANGED_NOTE}
    assert not any(standing.quotable.values())


def test_the_latest_complete_calibration_decides_each_measure(tmp_path: Path) -> None:
    for run_id, started, quotable, complete, split in [
        ("2026-12-20-judge-test-live-aaaaaaaa", "2026-12-20T09:00:00Z", True, True, "test"),
        ("2026-12-22-judge-test-live-bbbbbbbb", "2026-12-22T09:00:00Z", False, True, "test"),
        ("2026-12-23-judge-test-live-cccccccc", "2026-12-23T09:00:00Z", True, False, "test"),
        ("2026-12-24-judge-dev-live-dddddddd", "2026-12-24T09:00:00Z", True, True, "dev"),
    ]:
        write_summary(
            tmp_path,
            run_id,
            digest=DIGEST,
            started=started,
            quotable={"correctness": quotable, "grounded": True},
            complete=complete,
            split=split,
        )

    standing = judge_standing(DIGEST, tmp_path)

    assert standing.calibration_run_id == "2026-12-22-judge-test-live-bbbbbbbb"
    assert standing.quotable == {"faithfulness": True, "key_point_coverage": False}
    assert standing.notes == {"key_point_coverage": BELOW_RULE_NOTE}
