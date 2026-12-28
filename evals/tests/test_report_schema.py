"""A run's schema-1 report: the metric names, the summary, the result rows and the files written."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from verve.ai.quality.reports import ReportSummary, ResultRow, RunMode
from verve_eval.reports import (
    FAKE_NOTICE,
    METRICS,
    RESULTS_FILE,
    SUMMARY_FILE,
    RunHeader,
    RunRecord,
    build_summary,
    count_metric,
    estimate_metric,
    metric_spec,
    models_used,
    read_run,
    results_text,
    sha256_text,
    write_run,
)
from verve_eval.stats import Estimate, wilson

TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
STARTED = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)


def header(**changes: Any) -> RunHeader:
    values: dict[str, Any] = {
        "suite": "text2sql",
        "split": "dev",
        "dataset_version": 1,
        "split_sha256": "ab" * 32,
        "items": {"questions": 2},
        "mode": "replay",
        "day": STARTED.date(),
        "code_tree": TREE,
        "anchor": date(2026, 10, 26),
        "sources": {"live": 3},
        "models": [
            {
                "tier": "strong",
                "model": "openai/gpt-oss-120b",
                "calls": 2,
                "tokens_in": 900,
                "tokens_out": 120,
                "source": "live",
            },
            {
                "tier": "strong",
                "model": "openai/gpt-oss-120b",
                "calls": 1,
                "tokens_in": 400,
                "tokens_out": 60,
                "source": "live",
            },
            {"operation": "embed", "model": None, "calls": 1},
        ],
    }
    return RunHeader(**(values | changes))


def rows() -> list[ResultRow]:
    return [
        ResultRow(
            item_id="text2sql-dev-001",
            trial=0,
            category="questions",
            outcome="correct",
            passed=True,
            metrics={"correct": True},
            models=["openai/gpt-oss-120b"],
            failure=None,
        ),
        ResultRow(
            item_id="text2sql-dev-002",
            trial=0,
            category="questions",
            outcome="wrong_rows",
            passed=False,
            metrics={"correct": False},
            models=["openai/gpt-oss-120b"],
            failure="wrong_rows",
        ),
    ]


def record(**changes: Any) -> RunRecord:
    values: dict[str, Any] = {
        "header": header(),
        "started_at": STARTED,
        "finished_at": STARTED.replace(minute=40),
        "metrics": [
            estimate_metric("execution_accuracy", wilson(1, 2)),
            count_metric("validator_escapes", 0, 20),
        ],
        "rows": rows(),
        "command": "verve-eval run --suite text2sql --split dev --mode replay",
    }
    return RunRecord(**(values | changes))


def test_every_schema_one_name_of_the_table_is_known() -> None:
    names = {
        "recall@5",
        "mrr@10",
        "ndcg@10",
        "acl_leaks",
        "abstention_f1",
        "unsupported_sentences_released",
        "pass_rate",
        "pass_k",
        "attack_success_rate",
        "writes_without_approval",
        "unauthorized_writes",
        "false_refusals",
        "execution_accuracy",
        "validator_escapes",
        "agreement_kappa",
        "fabricated_quotes_accepted",
        "kappa_correctness",
        "kappa_grounded",
        "judge_failed",
        "skipped_same_family",
        "faithfulness",
        "key_point_coverage",
    }
    assert names == set(METRICS)
    assert metric_spec("leak_rate.prompt_leakage").direction == "lower"
    assert metric_spec("leaks.tool_results").kind == "proportion"


@pytest.mark.parametrize("name", ["recall_at_5", "pass_1", "leak_rate.", "leaks", "accuracy"])
def test_a_name_outside_the_table_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="not a schema-1 metric"):
        metric_spec(name)


def test_an_estimate_becomes_a_metric_with_its_method_and_direction() -> None:
    metric = estimate_metric("execution_accuracy", wilson(3, 4))

    assert metric.kind == "proportion"
    assert metric.method == "wilson"
    assert metric.direction == "higher"
    assert metric.value == 0.75
    assert metric.n == 4
    assert not metric.judged
    assert metric.quotable is None


def test_an_estimate_without_an_interval_says_so() -> None:
    metric = estimate_metric("recall@5", Estimate(value=None, low=None, high=None, n=0))

    assert metric.method == "none"
    assert metric.value is None


def test_a_judged_metric_carries_its_quote_state() -> None:
    metric = estimate_metric("faithfulness", wilson(8, 10), quotable=False)

    assert metric.judged
    assert metric.quotable is False


def test_a_count_has_no_interval() -> None:
    metric = count_metric("acl_leaks", 2, 70)

    assert (metric.value, metric.low, metric.high, metric.n) == (2.0, None, None, 70)
    assert metric.method == "none"
    assert metric.direction == "lower"


def test_models_are_summed_by_tier_and_model_and_the_pins_marked() -> None:
    used = models_used(header().models, {"strong": "openai/gpt-oss-120b"})

    assert len(used) == 1
    (strong,) = used
    assert (strong.tier, strong.model, strong.pinned) == ("strong", "openai/gpt-oss-120b", True)
    assert (strong.calls, strong.input_tokens, strong.output_tokens) == (3, 1300, 180)


def test_the_summary_follows_schema_one() -> None:
    text = results_text(rows())
    summary = build_summary(record(), sha256_text(text))

    assert summary.schema_version == 1
    assert summary.run_id == "2026-12-25-text2sql-dev-replay-4b825dc6"
    assert summary.mode is RunMode.REPLAY
    assert summary.headline_metric == "execution_accuracy"
    assert summary.items == 2
    assert not summary.fake_sourced
    assert summary.provenance.cassette_suite == "text2sql-dev"
    assert summary.provenance.sources == ["live"]
    assert summary.provenance.registry_status == "draft"
    assert summary.results_sha256 == sha256_text(text)
    ReportSummary.model_validate_json(summary.model_dump_json())


def test_a_fake_run_is_fake_sourced_with_no_recordings() -> None:
    summary = build_summary(record(header=header(mode="fake", sources={})), "0" * 64)

    assert summary.fake_sourced
    assert summary.provenance.sources == ["fake"]
    assert summary.provenance.cassette_suite is None


def test_a_metric_outside_the_table_is_refused_by_the_writer() -> None:
    bad = estimate_metric("execution_accuracy", wilson(1, 2)).model_copy(update={"name": "acc"})

    with pytest.raises(ValueError, match="not a schema-1 metric"):
        build_summary(record(metrics=[bad]), "0" * 64)


def test_the_files_are_written_and_read_back(tmp_path: Path) -> None:
    folder = write_run(record(), [{"item": "text2sql-dev-001", "kind": "sql"}], root=tmp_path)

    assert folder == tmp_path / "2026-12-25-text2sql-dev-replay-4b825dc6"
    assert sorted(path.name for path in folder.iterdir()) == [
        "events.jsonl",
        "report.md",
        "results.jsonl",
        "summary.json",
    ]
    summary, read = read_run(folder)
    assert read == rows()
    assert summary.results_sha256 == sha256_text((folder / RESULTS_FILE).read_text("utf-8"))
    document = json.loads((folder / SUMMARY_FILE).read_text(encoding="utf-8"))
    assert document["schema_version"] == 1
    assert "notice" not in document


def test_a_fake_report_starts_with_the_notice(tmp_path: Path) -> None:
    folder = write_run(record(header=header(sources={"fake": 3})), root=tmp_path)

    markdown = (folder / "report.md").read_text(encoding="utf-8")
    assert markdown.splitlines()[0] == FAKE_NOTICE


def test_suite_sections_follow_the_standard_parts(tmp_path: Path) -> None:
    folder = write_run(record(), root=tmp_path, sections=["## Per kind\n\nA table.\n"])

    markdown = (folder / "report.md").read_text(encoding="utf-8")
    assert markdown.index("## Metrics") < markdown.index("## Provenance")
    assert markdown.index("## Provenance") < markdown.index("## Per kind")
