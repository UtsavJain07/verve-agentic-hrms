"""The `judge` suite's schema-1 report: a result row per item, and agreement computed from the rows.

Each row holds the judge's grades and the owner's as numbers (correctness 0 incorrect, 1 partial,
2 correct; grounded as a flag) and the unsupported-sentence counts, so `verify-report` recomputes
every figure from `results.jsonl` alone. The metrics are `kappa_correctness` and `kappa_grounded`
(bootstrap intervals), `judge_failed` and `skipped_same_family`; `extra` holds the confusion
tables, the sentence F1 (reported, never quoted), the prompt's SHA-256 and, per measure, whether
the quote rule passes. A dev run tunes the rubric and is never quotable; only a complete test run
is a calibration the other suites' judged metrics may cite.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from verve.ai.quality.reports import CategoryBreakdown, JudgeUse, MetricValue, ResultRow
from verve_eval.datasets.schema import Split
from verve_eval.judge.agreement import JUDGE_MODEL, Agreement, Pair, SentenceCounts, agreement_of
from verve_eval.judge.prompt import prompt_sha256
from verve_eval.judge.schema import CORRECTNESS_LEVELS, JudgeItem
from verve_eval.provenance import split_status
from verve_eval.reports import (
    REPORTS_DIR,
    SUMMARY_FILE,
    RunHeader,
    RunRecord,
    count_metric,
    estimate_metric,
)
from verve_eval.stats import quotable

if TYPE_CHECKING:
    from verve_eval.judge.grading import JudgeOutcome

CODES: Final = {level: code for code, level in enumerate(CORRECTNESS_LEVELS)}
TUNING_NOTE: Final = "judge-dev tunes the rubric: never quotable"
QUOTABLE_NOTE: Final = "quotable: kappa at least 0.6, lower end at least 0.4"
NOT_QUOTABLE_NOTE: Final = "not quotable: below the quote rule (0.6, lower end 0.4)"
JUDGE_TIER: Final = "judge"
NO_CALIBRATION_NOTE: Final = "measured, not quotable: no judge calibration with this prompt yet"
RUBRIC_CHANGED_NOTE: Final = "not quotable: rubric changed since calibration"
BELOW_RULE_NOTE: Final = "not quotable: the judge's agreement is below the quote rule"
# Which agreement measure each judged metric rests on.
MEASURE_OF: Final = {"faithfulness": "grounded", "key_point_coverage": "correctness"}


@dataclass(frozen=True, slots=True)
class JudgeStanding:
    """Whether the judge's numbers may be quoted, from the latest calibration.

    Attributes:
        calibration_run_id: The complete judge test run with the current prompt; `None` if none.
        quotable: Per judged metric, whether it may be quoted.
        notes: Per judged metric, why not, when it may not.
    """

    calibration_run_id: str | None = None
    quotable: Mapping[str, bool] = field(default_factory=dict)
    notes: Mapping[str, str] = field(default_factory=dict)


def judge_standing(digest: str, reports: Path = REPORTS_DIR) -> JudgeStanding:
    """Return the judged metrics' standing from the latest complete calibration in `reports`.

    The latest complete judge run on the test split graded with the prompt `digest` decides, per
    measure; with none, a calibration with another prompt means the rubric changed since.
    """
    same: list[tuple[str, str, Mapping[str, Any]]] = []
    other = False
    for path in sorted(reports.glob(f"*/{SUMMARY_FILE}")) if reports.is_dir() else []:
        summary = json.loads(path.read_text(encoding="utf-8"))
        if summary.get("suite") != "judge" or summary.get("split") != Split.TEST.value:
            continue
        if not summary.get("complete") or not summary.get("extra", {}).get("calibration"):
            continue
        judge = summary.get("provenance", {}).get("judge") or {}
        if judge.get("prompt_sha256") == digest:
            same.append((summary["started_at"], summary["run_id"], summary["extra"]))
        else:
            other = True
    if not same:
        note = RUBRIC_CHANGED_NOTE if other else NO_CALIBRATION_NOTE
        return JudgeStanding(
            quotable=dict.fromkeys(MEASURE_OF, False), notes=dict.fromkeys(MEASURE_OF, note)
        )
    _, run_id, block = max(same)
    quotable = {name: bool(block["quotable"][measure]) for name, measure in MEASURE_OF.items()}
    notes = {name: BELOW_RULE_NOTE for name, passed in quotable.items() if not passed}
    return JudgeStanding(calibration_run_id=run_id, quotable=quotable, notes=notes)


def result_row(item: JudgeItem, outcome: "JudgeOutcome") -> ResultRow:
    """Return an item's row: the judge's grades and the owner's, as numbers and flags."""
    verdict, label = outcome.verdict, item.label
    sentences = (
        SentenceCounts.of(verdict.unsupported, label.unsupported)
        if verdict is not None and label is not None
        else None
    )
    metrics: dict[str, float | int | bool | None] = {
        "judge_correctness": CODES[verdict.correctness] if verdict is not None else None,
        "judge_grounded": verdict.grounded if verdict is not None else None,
        "label_correctness": CODES[label.correctness] if label is not None else None,
        "label_grounded": label.grounded if label is not None else None,
        "unsupported_both": sentences.both if sentences else None,
        "unsupported_judge_only": sentences.judge_only if sentences else None,
        "unsupported_label_only": sentences.label_only if sentences else None,
        "repaired": outcome.repaired,
    }
    passed = (
        verdict.correctness == label.correctness and verdict.grounded == label.grounded
        if verdict is not None and label is not None
        else None
    )
    return ResultRow(
        item_id=item.id,
        trial=0,
        category=item.source.suite,
        outcome=outcome.status,
        passed=passed,
        metrics=metrics,
        models=[outcome.model] if outcome.model else [],
        failure=outcome.failure,
    )


def pairs_of(rows: Sequence[ResultRow]) -> list[Pair]:
    """Return the label and verdict of each row that has both."""
    pairs: list[Pair] = []
    for row in rows:
        values = row.metrics
        judged, labelled = values.get("judge_correctness"), values.get("label_correctness")
        if judged is None or labelled is None:
            continue
        pairs.append(
            Pair(
                label_correctness=CORRECTNESS_LEVELS[int(labelled)],
                judge_correctness=CORRECTNESS_LEVELS[int(judged)],
                label_grounded=bool(values["label_grounded"]),
                judge_grounded=bool(values["judge_grounded"]),
                sentences=SentenceCounts(
                    int(values.get("unsupported_both") or 0),
                    int(values.get("unsupported_judge_only") or 0),
                    int(values.get("unsupported_label_only") or 0),
                ),
            )
        )
    return pairs


def judge_model(header: RunHeader) -> str:
    """Return the model the run's judge calls went to (the registry's judge before any call)."""
    for row in header.models:
        if row.get("tier") == JUDGE_TIER and row.get("model"):
            return str(row["model"])
    return JUDGE_MODEL


def judge_metrics(
    rows: Sequence[ResultRow], agreement: Agreement, *, split: str
) -> list[MetricValue]:
    """Return the suite's metrics from its rows and their agreement."""
    notes = {}
    for name, estimate in (
        ("kappa_correctness", agreement.correctness),
        ("kappa_grounded", agreement.grounded),
    ):
        if split != Split.TEST.value:
            notes[name] = TUNING_NOTE
        else:
            notes[name] = QUOTABLE_NOTE if quotable(estimate) else NOT_QUOTABLE_NOTE
    return [
        estimate_metric(
            "kappa_correctness", agreement.correctness, note=notes["kappa_correctness"]
        ),
        estimate_metric("kappa_grounded", agreement.grounded, note=notes["kappa_grounded"]),
        count_metric("judge_failed", _outcomes(rows, "judge_failed"), len(rows)),
        count_metric("skipped_same_family", _outcomes(rows, "same_family"), len(rows)),
    ]


def judge_record(
    header: RunHeader,
    rows: Sequence[ResultRow],
    *,
    started_at: datetime,
    complete: bool,
    sha256: str | None = None,
) -> RunRecord:
    """Return the run's schema-1 record, every figure computed from `rows`.

    Args:
        header: What the run measured, and with what.
        rows: A row per item, in id order.
        started_at: When the run started.
        complete: Whether every item ran.
        sha256: The prompt's digest the run graded with; the current prompt file's when unset.
    """
    digest = sha256 or prompt_sha256()
    model = judge_model(header)
    agreement = agreement_of(pairs_of(rows), model=model, prompt_sha256=digest)
    calibration = complete and header.split == Split.TEST.value
    return RunRecord(
        header=header,
        started_at=started_at,
        metrics=judge_metrics(rows, agreement, split=header.split),
        rows=list(rows),
        categories=categories(rows),
        extra=extra(agreement, split=header.split, calibration=calibration),
        complete=complete,
        registry_status=split_status("judge", header.split),
        judge=JudgeUse(
            model=model,
            prompt_sha256=digest,
            calibration_run_id=header.run_id if calibration else None,
        ),
    )


def extra(agreement: Agreement, *, split: str, calibration: bool) -> dict[str, Any]:
    """Return the suite's own block: confusion tables, sentence F1, the prompt, the quote rule."""
    grounded = agreement.confusion_grounded
    test = split == Split.TEST.value
    return {
        "role": "calibration" if test else "tuning",
        "calibration": calibration,
        "labelled_and_judged": agreement.n,
        "prompt_sha256": agreement.prompt_sha256,
        "judge_model": agreement.model,
        "confusion": {
            "correctness": {
                "levels": list(CORRECTNESS_LEVELS),
                "rows": "owner",
                "columns": "judge",
                "counts": agreement.confusion_correctness,
            },
            "grounded": {
                "both_grounded": grounded.true_positive,
                "judge_only_grounded": grounded.false_positive,
                "owner_only_grounded": grounded.false_negative,
                "neither_grounded": grounded.true_negative,
            },
        },
        "sentence_f1": None if agreement.sentence_f1 is None else round(agreement.sentence_f1, 4),
        "quotable": {
            "correctness": test and quotable(agreement.correctness),
            "grounded": test and quotable(agreement.grounded),
        },
    }


def categories(rows: Sequence[ResultRow]) -> list[CategoryBreakdown]:
    """Return the failures and skips by the flow the answers came from."""
    names = sorted({row.category for row in rows})
    breakdown: list[CategoryBreakdown] = []
    for name in names:
        members = [row for row in rows if row.category == name]
        breakdown.append(
            CategoryBreakdown(
                category=name,
                n=len(members),
                metrics=[
                    count_metric("judge_failed", _outcomes(members, "judge_failed"), len(members)),
                    count_metric(
                        "skipped_same_family", _outcomes(members, "same_family"), len(members)
                    ),
                ],
            )
        )
    return breakdown


def sections(record: RunRecord, split: Split) -> list[str]:
    """Return the report's own Markdown: the confusion tables and the sentence agreement."""
    block: Mapping[str, Any] = record.extra
    confusion = block["confusion"]
    levels = confusion["correctness"]["levels"]
    lines = [
        "## Agreement with the owner",
        "",
        (
            "This run tunes the rubric on judge-dev: its figures are never quotable."
            if split is not Split.TEST
            else "This run is on judge-test, the calibration the quote rule reads."
        ),
        "",
        f"Items both labelled and judged: {block['labelled_and_judged']}.",
        "",
        "Correctness (rows: the owner; columns: the judge):",
        "",
        "| Owner | " + " | ".join(levels) + " |",
        "| --- | " + " | ".join("---" for _ in levels) + " |",
    ]
    for level, counts in zip(levels, confusion["correctness"]["counts"], strict=True):
        lines.append(f"| {level} | " + " | ".join(str(count) for count in counts) + " |")
    grounded = confusion["grounded"]
    lines += [
        "",
        "Grounded:",
        "",
        "| | Judge grounded | Judge not grounded |",
        "| --- | --- | --- |",
        f"| Owner grounded | {grounded['both_grounded']} | {grounded['owner_only_grounded']} |",
        f"| Owner not grounded | {grounded['judge_only_grounded']} | "
        f"{grounded['neither_grounded']} |",
        "",
        "Unsupported sentences, F1 of the judge's list against the owner's (never quoted): "
        + ("not measured" if block["sentence_f1"] is None else f"{block['sentence_f1']:.3f}")
        + ".",
        "",
        f"Prompt SHA-256: `{block['prompt_sha256']}`.",
    ]
    return ["\n".join(lines)]


def _outcomes(rows: Sequence[ResultRow], outcome: str) -> int:
    return sum(row.outcome == outcome for row in rows)
