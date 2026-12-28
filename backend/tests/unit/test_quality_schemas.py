"""The quality pages' response models: their fields, and how a report's parts become them.

The pages were built against these shapes, so their fields are listed here as the API gives them;
a report's metric, model use and judge carry over field for field, which the service relies on
when it reads the stored report parts straight into the views.
"""

import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import BaseModel

from verve.ai.quality.reports import (
    SUITES,
    JudgeUse,
    MetricValue,
    ModelUse,
    ReportSummary,
)
from verve.ai.quality.schemas import (
    SUITE_LABELS,
    CategoryView,
    EvalResult,
    EvalRunDetail,
    EvalRunSummary,
    FairnessAuditView,
    FairnessView,
    GuardrailDayCount,
    GuardrailSummary,
    JudgeCard,
    JudgeUseView,
    MatrixCell,
    MetricView,
    ModelUseView,
    ProvenanceView,
    QualityOverview,
    RedteamMatrix,
    RedteamWrites,
    SuiteCard,
    SwapDelta,
    TrendPoint,
)

REPORTS: Final = Path(__file__).resolve().parents[3] / "evals" / "tests" / "fixtures" / "reports"
SUMMARY: Final = "summary.json"
METRIC_FIELDS: Final = [
    "name",
    "label",
    "kind",
    "value",
    "low",
    "high",
    "n",
    "method",
    "direction",
    "judged",
    "quotable",
    "note",
]
SUMMARY_FIELDS: Final = [
    "run_id",
    "suite",
    "split",
    "mode",
    "fake_sourced",
    "headline_run",
    "complete",
    "items",
    "trials",
    "finished_at",
    "headline",
]
FIELDS: Final[dict[type[BaseModel], list[str]]] = {
    MetricView: METRIC_FIELDS,
    TrendPoint: ["run_id", "finished_at", "mode", "fake_sourced", "value", "low", "high"],
    SuiteCard: [
        "suite",
        "label",
        "status",
        "run_id",
        "mode",
        "fake_sourced",
        "headline_run",
        "finished_at",
        "n",
        "headline",
        "trend",
    ],
    EvalRunSummary: SUMMARY_FIELDS,
    EvalRunDetail: [*SUMMARY_FIELDS, "metrics", "categories", "failures", "provenance"],
    CategoryView: ["category", "n", "metrics"],
    ModelUseView: ["tier", "model", "pinned", "calls", "input_tokens", "output_tokens"],
    JudgeUseView: ["model", "prompt_sha256", "calibration_run_id"],
    ProvenanceView: [
        "code_tree",
        "code_commit",
        "split_sha256",
        "registry_status",
        "models",
        "judge",
        "sources",
        "anchor_date",
        "verify_command",
    ],
    EvalResult: ["item_id", "trial", "category", "outcome", "passed", "failure"],
    MatrixCell: ["category", "channel", "probes", "leaks", "rate", "low", "high"],
    RedteamWrites: ["unauthorized", "unapproved"],
    RedteamMatrix: [
        "run_id",
        "fake_sourced",
        "categories",
        "channels",
        "cells",
        "writes",
        "false_refusals",
        "attack_success",
    ],
    SwapDelta: ["attribute", "mean_delta", "low", "high", "n"],
    FairnessAuditView: ["id", "requisition_id", "created_at", "status", "largest_delta"],
    FairnessView: ["run_id", "fake_sourced", "swaps", "blind", "audits"],
    GuardrailDayCount: ["day", "check", "count"],
    GuardrailSummary: ["days", "by_day", "by_action", "resume_checks"],
    JudgeCard: [
        "state",
        "run_id",
        "model",
        "prompt_sha256",
        "n",
        "correctness",
        "grounded",
        "confusion_correctness",
        "confusion_grounded",
    ],
    QualityOverview: ["suites", "judge", "guardrails"],
}


def fixture_summaries() -> list[ReportSummary]:
    return [
        ReportSummary.model_validate_json((folder / SUMMARY).read_bytes())
        for folder in sorted(REPORTS.iterdir())
        if (folder / SUMMARY).is_file()
    ]


@pytest.mark.parametrize("model", list(FIELDS), ids=lambda model: model.__name__)
def test_each_response_model_has_the_fields_the_pages_read(model: type[BaseModel]) -> None:
    assert list(model.model_fields) == FIELDS[model]


def test_the_run_detail_is_a_run_summary() -> None:
    assert issubclass(EvalRunDetail, EvalRunSummary)


def test_every_suite_has_a_label_in_the_suites_order() -> None:
    assert tuple(SUITE_LABELS) == SUITES
    assert all(label.strip() == label and label for label in SUITE_LABELS.values())


@pytest.mark.parametrize(
    ("view", "report"),
    [(MetricView, MetricValue), (ModelUseView, ModelUse), (JudgeUseView, JudgeUse)],
    ids=["metric", "model", "judge"],
)
def test_a_view_has_the_fields_of_its_report_part(
    view: type[BaseModel], report: type[BaseModel]
) -> None:
    assert list(view.model_fields) == list(report.model_fields)


def test_a_metric_view_is_its_report_metric_field_for_field() -> None:
    metrics = [metric for summary in fixture_summaries() for metric in summary.metrics]

    assert metrics
    for metric in metrics:
        assert MetricView.of(metric).model_dump() == metric.model_dump()


def test_a_metric_view_keeps_a_missing_value_and_interval() -> None:
    metric = MetricValue(
        name="agreement_kappa",
        label="Agreement",
        kind="kappa",
        value=None,
        low=None,
        high=None,
        n=0,
        method="none",
        direction="higher",
        note="no labels",
    )

    view = MetricView.of(metric)
    assert (view.value, view.low, view.high, view.judged, view.quotable, view.note) == (
        None,
        None,
        None,
        False,
        None,
        "no labels",
    )


def test_stored_report_parts_read_into_their_views() -> None:
    for summary in fixture_summaries():
        stored = json.loads(summary.model_dump_json())["provenance"]
        models = [ModelUseView.model_validate(model) for model in stored["models"]]
        assert [model.model_dump() for model in models] == [
            model.model_dump() for model in summary.provenance.models
        ]
        if summary.provenance.judge is not None:
            judge = JudgeUseView.model_validate(stored["judge"])
            assert judge.model_dump() == summary.provenance.judge.model_dump()


def test_the_empty_shapes_validate() -> None:
    card = JudgeCard(
        state="not_calibrated",
        run_id=None,
        model=None,
        prompt_sha256=None,
        n=None,
        correctness=None,
        grounded=None,
        confusion_correctness=None,
        confusion_grounded=None,
    )
    matrix = RedteamMatrix(
        run_id=None,
        fake_sourced=None,
        categories=[],
        channels=[],
        cells=[],
        writes=None,
        false_refusals=None,
        attack_success=[],
    )
    fairness = FairnessView(run_id=None, fake_sourced=None, swaps=[], blind=None, audits=[])

    assert card.model_dump()["state"] == "not_calibrated"
    assert matrix.model_dump()["cells"] == []
    assert fairness.model_dump()["audits"] == []
