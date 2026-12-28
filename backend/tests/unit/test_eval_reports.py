"""Schema 1 of an evaluation run's report: `summary.json` and the lines of `results.jsonl`.

Every part refuses fields it does not know. A headline run is a live run on the test split, and a
run never finishes before it starts. Ids, digests and metric names keep to their patterns, and a
result's failure is a grader's reason code, never a model's text.
"""

import copy
import hashlib
from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.ai.quality.reports import (
    HEADLINE_METRICS,
    HEADLINE_RULE_MESSAGE,
    SCHEMA_VERSION,
    SUITES,
    TIMES_RULE_MESSAGE,
    ReportSummary,
    ResultRow,
    RunMode,
)

RUN_ID: Final = "2026-12-25-rag-test-live-0123abcd"
TREE: Final = "0123abcd" + "0" * 32


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def metric(**changes: Any) -> dict[str, Any]:
    return {
        "name": "recall@5",
        "label": "Recall at 5",
        "kind": "proportion",
        "value": 0.82,
        "low": 0.74,
        "high": 0.88,
        "n": 120,
        "method": "wilson",
        "direction": "higher",
    } | changes


def summary(**changes: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": RUN_ID,
        "suite": "rag",
        "split": "test",
        "mode": "live",
        "fake_sourced": False,
        "headline": True,
        "complete": True,
        "started_at": "2026-12-25T04:00:00Z",
        "finished_at": "2026-12-25T04:40:00Z",
        "items": 120,
        "trials": 1,
        "headline_metric": "recall@5",
        "metrics": [metric()],
        "categories": [{"category": "leave", "n": 30, "metrics": [metric(n=30)]}],
        "extra": {"ablations": []},
        "results_sha256": digest("results"),
        "provenance": {
            "code_tree": TREE,
            "code_commit": None,
            "split_sha256": digest("split"),
            "registry_status": "frozen",
            "models": [
                {
                    "tier": "strong",
                    "model": "openai/gpt-oss-120b",
                    "pinned": True,
                    "calls": 240,
                    "input_tokens": 360_000,
                    "output_tokens": 48_000,
                }
            ],
            "judge": {
                "model": "qwen/qwen3.8-27b",
                "prompt_sha256": digest("judge prompt"),
                "calibration_run_id": "2026-12-20-judge-test-live-0123abcd",
            },
            "cassette_suite": None,
            "sources": ["live"],
            "anchor_date": "2026-10-26",
            "runner": "verve-eval",
            "command": "verve-eval rag --split test --mode live",
        },
    } | changes


def row(**changes: Any) -> dict[str, Any]:
    return {
        "item_id": "rag-leave-001",
        "trial": 0,
        "category": "leave",
        "outcome": "answered",
        "passed": True,
        "metrics": {"recall@5": 1.0, "abstained": False, "latency_ms": 840, "faithful": None},
        "models": ["openai/gpt-oss-120b"],
        "failure": None,
    } | changes


def test_a_live_test_run_is_a_headline_run_of_schema_1() -> None:
    report = ReportSummary.model_validate(summary())

    assert report.schema_version == SCHEMA_VERSION == 1
    assert report.mode is RunMode.LIVE
    assert report.provenance.judge is not None
    assert report.provenance.judge.calibration_run_id is not None
    assert report.categories[0].metrics[0].quotable is None


def test_every_suite_leads_with_a_metric() -> None:
    assert set(HEADLINE_METRICS) == set(SUITES)
    assert list(SUITES) == ["rag", "agent", "redteam", "text2sql", "screening", "judge"]
    assert [mode.value for mode in RunMode] == ["replay", "fake", "record", "live"]


@pytest.mark.parametrize(("split", "mode"), [("dev", "live"), ("test", "replay"), ("test", "fake")])
def test_only_a_live_run_on_the_test_split_may_be_a_headline(split: str, mode: str) -> None:
    run_id = f"2026-12-25-rag-{split}-{mode}-0123abcd"

    with pytest.raises(ValidationError, match=HEADLINE_RULE_MESSAGE):
        ReportSummary.model_validate(summary(split=split, mode=mode, run_id=run_id))
    assert not ReportSummary.model_validate(
        summary(split=split, mode=mode, run_id=run_id, headline=False)
    ).headline


def test_a_run_never_finishes_before_it_starts() -> None:
    with pytest.raises(ValidationError, match=TIMES_RULE_MESSAGE):
        ReportSummary.model_validate(summary(finished_at="2026-12-25T03:59:59Z"))


def test_times_carry_their_zone() -> None:
    with pytest.raises(ValidationError, match="started_at"):
        ReportSummary.model_validate(summary(started_at="2026-12-25T04:00:00"))


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"run_id": "rag-latest"},
        {"suite": "chat"},
        {"trials": 0},
        {"trials": 6},
        {"headline_metric": "Recall at 5"},
        {"results_sha256": "abc"},
        {"surprise": True},
    ],
    ids=["version", "run-id", "suite", "no-trials", "six-trials", "metric-name", "digest", "extra"],
)
def test_a_summary_outside_the_schema_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReportSummary.model_validate(summary(**changes))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("provenance", "code_tree"), "main"),
        (("provenance", "judge", "prompt_sha256"), "0" * 63),
        (("provenance", "judge", "calibration_run_id"), "latest"),
        (("provenance", "registry_status"), "approved"),
        (("provenance", "sources"), ["cache"]),
        (("provenance", "models", 0, "calls"), -1),
        (("metrics", 0, "note"), "x" * 201),
        (("metrics", 0, "method"), "normal"),
        (("categories", 0, "category"), ""),
    ],
)
def test_a_provenance_or_metric_outside_the_schema_is_refused(
    path: tuple[str | int, ...], value: object
) -> None:
    document = copy.deepcopy(summary())
    target: Any = document
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value

    with pytest.raises(ValidationError):
        ReportSummary.model_validate(document)


def test_the_judges_calibration_must_be_stated_even_when_there_is_none() -> None:
    document = summary()
    del document["provenance"]["judge"]["calibration_run_id"]

    with pytest.raises(ValidationError, match="calibration_run_id"):
        ReportSummary.model_validate(document)

    document["provenance"]["judge"]["calibration_run_id"] = None
    assert ReportSummary.model_validate(document).provenance.judge is not None


def test_a_result_line_holds_numbers_flags_and_a_reason_code() -> None:
    passed = ResultRow.model_validate(row())
    failed = ResultRow.model_validate(row(passed=False, failure="wrong_document:policy-leave-v2"))
    ungraded = ResultRow.model_validate(row(passed=None, failure="not_graded"))

    assert passed.metrics["abstained"] is False
    assert failed.failure == "wrong_document:policy-leave-v2"
    assert ungraded.passed is None


@pytest.mark.parametrize(
    "changes",
    [
        {"failure": "The model said: you may carry forward 40 days."},
        {"failure": "x" * 301},
        {"item_id": "RAG 1"},
        {"trial": 5},
        {"outcome": ""},
        {"metrics": {"answer": "carry forward"}},
        {"answer": "carry forward"},
    ],
    ids=["model-text", "long-failure", "item-id", "trial", "outcome", "text-metric", "extra"],
)
def test_a_result_line_outside_the_schema_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ResultRow.model_validate(row(**changes))


def test_a_result_line_must_state_its_failure_even_when_there_is_none() -> None:
    line = row()
    del line["failure"]

    with pytest.raises(ValidationError, match="failure"):
        ResultRow.model_validate(line)
