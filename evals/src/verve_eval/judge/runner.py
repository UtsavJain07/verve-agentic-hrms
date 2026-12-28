"""Running the judge over its items, and the `judge` suite's report.

`judge_item` grades one item (`judge.grading`: one structured call on the `judge` tier, one
repair, then `judge_failed`; a `qwen/` answer skipped as `same_family`).

`run_judge` runs a split's items through the run's gateway (recordings in `judge-<split>`), passing
each through the live run's gate, and writes the schema-1 report (`judge/report.py`). The test
split is the calibration: it runs only when every item has the owner's label and the rubric's row
in `REGISTRY.md` is `frozen` at the current prompt's SHA-256; the dev split tunes the rubric and is
never quotable. No database is needed.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

from verve.ai.llm.ledger import CallRecord, MemoryUsageSink
from verve.ai.llm.types import BudgetClass, CallContext, Purpose
from verve.ai.quality.reports import ResultRow
from verve.core.config import LlmSettings
from verve_eval.datasets.schema import Split
from verve_eval.judge.grading import (
    SAME_FAMILY_PREFIX,
    JudgeOutcome,
    JudgeStatus,
    judge_answer,
    judge_item,
    verdict_problem,
)
from verve_eval.judge.items import DATASET_VERSION, items_sha256, load_items
from verve_eval.judge.prompt import PROMPT_FILE, prompt_sha256
from verve_eval.judge.report import judge_record, result_row, sections
from verve_eval.judge.schema import JudgeItem
from verve_eval.live.hooks import LiveStop, item_gate, run_gateway, run_started_at
from verve_eval.live.ledger import Stop
from verve_eval.provenance import REGISTRY_FILE, registry_row
from verve_eval.rag.runner import LLM_MODES, EvalSettings, RunMode
from verve_eval.reports import RunHeader, write_run

SUITE: Final = "judge"
RUBRIC_ROW: Final = ("file", PROMPT_FILE.name)
__all__ = [
    "SAME_FAMILY_PREFIX",
    "JudgeOptions",
    "JudgeOutcome",
    "JudgeRunResult",
    "JudgeStatus",
    "judge_answer",
    "judge_item",
    "run_judge",
    "verdict_problem",
]


@dataclass(frozen=True, slots=True)
class JudgeOptions:
    """What a judge run does.

    Attributes:
        split: `dev` (tuning) or `test` (the calibration).
        mode: How the judge is reached.
        anchor: The frozen clock's anchor date (the report's provenance; the judge reads no
            clock).
        code_tree: The tree id of the evaluated files.
        only: Judge only these items; all when empty.
        items: The file of items; the split's file in `evals/datasets/judge` when unset.
        registry: The registry whose rubric row the test split needs frozen.
        reports: The folder reports are written into; unset, `reports.chosen_root` decides.
    """

    split: Split
    mode: RunMode
    anchor: date
    code_tree: str
    only: tuple[str, ...] = ()
    items: Path | None = None
    registry: Path = REGISTRY_FILE
    reports: Path | None = None


@dataclass(frozen=True, slots=True)
class JudgeRunResult:
    """What a judge run did, and where its report is.

    Attributes:
        header: The report's header.
        outcomes: The outcome of each item judged in this process, in id order.
        rows: Every item's result row, those a resumed run finished before included.
        folder: The report's folder.
        stopped: Why a live run stopped early; `None` when every item ran.
    """

    header: RunHeader
    outcomes: list[JudgeOutcome]
    rows: list[ResultRow]
    folder: Path
    stopped: Stop | None = None


def check_options(options: JudgeOptions, items: Sequence[JudgeItem]) -> None:
    """Refuse the test split until it is labelled and the rubric is frozen.

    Raises:
        ValueError: If a test item has no label, or the rubric's row is not `frozen` at the
            current prompt's SHA-256.
    """
    if options.split is not Split.TEST:
        return
    unlabelled = [item.id for item in items if item.label is None]
    if unlabelled:
        raise ValueError(
            f"The judge's test split runs only when every item is labelled; "
            f"{len(unlabelled)} are not (first: {unlabelled[0]})."
        )
    text = options.registry.read_text(encoding="utf-8")
    try:
        row = registry_row(text, *RUBRIC_ROW)
    except LookupError as missing:
        raise ValueError(f"The judge's test split needs the rubric frozen: {missing}") from None
    if row.status != "frozen" or row.sha256 != prompt_sha256():
        raise ValueError(
            "The judge's test split runs only with the rubric frozen in REGISTRY.md at the "
            "current prompt's SHA-256."
        )


def judge_settings(settings: LlmSettings, options: JudgeOptions) -> LlmSettings:
    """Return the gateway's settings for a run: its mode and `judge-<split>`."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": f"{SUITE}-{options.split.value}",
            "app_anchor_date": options.anchor,
        }
    )


def select(items: Sequence[JudgeItem], only: Sequence[str]) -> list[JudgeItem]:
    """Return the items named in `only` (all when empty).

    Raises:
        ValueError: If a named item is not in the split.
    """
    if not only:
        return list(items)
    unknown = sorted(set(only) - {item.id for item in items})
    if unknown:
        raise ValueError(f"Not an item of the split: {', '.join(unknown)}.")
    return [item for item in items if item.id in only]


def run_judge(settings: EvalSettings, options: JudgeOptions) -> JudgeRunResult:
    """Judge a split's items and write the report.

    Raises:
        ValueError: If the options do not fit the split, or an item named in `only` is unknown.
        CassetteMiss: In replay mode, if a call has no recording.
    """
    split_items = load_items(options.split.value, options.items)
    check_options(options, split_items)
    items = select(split_items, options.only)
    return asyncio.run(run_items(judge_settings(settings, options), options, items, split_items))


async def run_items(
    settings: LlmSettings,
    options: JudgeOptions,
    items: Sequence[JudgeItem],
    split_items: Sequence[JudgeItem],
) -> JudgeRunResult:
    """Judge the items with the run's gateway, through the live run's gate, and write the report."""
    started = run_started_at()
    sink = MemoryUsageSink()
    gateway = run_gateway(settings, sessions=None, sink=sink)
    gate = item_gate()
    finished = gate.finished()
    call = CallContext(purpose=Purpose.JUDGE, budget_class=BudgetClass.EVAL)
    outcomes: list[JudgeOutcome] = []
    rows: list[ResultRow] = []
    stopped: Stop | None = None
    try:
        for item in items:
            earlier = finished.get((item.id, 0))
            if earlier is not None:
                rows.append(earlier)
                continue
            await gate.before(item.id)
            outcome = await judge_item(gateway, item, call=call)
            row = result_row(item, outcome)
            outcomes.append(outcome)
            rows.append(row)
            gate.after([row])
    except LiveStop as stop:
        stopped = stop.stop
    finally:
        await gateway.aclose()
    calls = ledger(sink.calls)
    header = RunHeader(
        suite=SUITE,
        split=options.split.value,
        dataset_version=DATASET_VERSION,
        split_sha256=items_sha256(split_items),
        items=counts(items),
        mode=options.mode.value,
        day=started.date(),
        code_tree=options.code_tree,
        anchor=options.anchor,
        sources=sources(calls),
        models=calls,
        options={"only": list(options.only), "budget_class": BudgetClass.EVAL.value},
    )
    record = judge_record(header, rows, started_at=started, complete=stopped is None)
    folder = write_run(
        record, events(outcomes), root=options.reports, sections=sections(record, options.split)
    )
    return JudgeRunResult(
        header=header, outcomes=outcomes, rows=rows, folder=folder, stopped=stopped
    )


def counts(items: Sequence[JudgeItem]) -> dict[str, int]:
    """Return how many items came from each flow."""
    totals: dict[str, int] = {}
    for item in items:
        totals[item.source.suite] = totals.get(item.source.suite, 0) + 1
    return dict(sorted(totals.items()))


def ledger(calls: Sequence[CallRecord]) -> list[dict[str, Any]]:
    """Return the run's chat calls by tier, model and source, with their tokens."""
    totals: dict[tuple[str, str, str | None], list[int]] = {}
    for record in calls:
        if record.model is None:
            continue
        tier = record.tier.value if record.tier is not None else record.operation.value
        source = record.source.value if record.source is not None else None
        entry = totals.setdefault((tier, record.model, source), [0, 0, 0])
        entry[0] += 1
        entry[1] += record.tokens_in
        entry[2] += record.tokens_out
    return [
        {
            "tier": tier,
            "model": model,
            "source": source,
            "calls": calls_made,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
        }
        for (tier, model, source), (calls_made, tokens_in, tokens_out) in sorted(
            totals.items(), key=lambda entry: [str(part) for part in entry[0]]
        )
    ]


def sources(calls: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Return how many calls each recording source answered."""
    totals: dict[str, int] = {}
    for row in calls:
        if row["source"] is not None:
            totals[row["source"]] = totals.get(row["source"], 0) + int(row["calls"])
    return totals


def events(outcomes: Sequence[JudgeOutcome]) -> list[dict[str, Any]]:
    """Return a line per item judged, for `events.jsonl`: the verdict, never the label."""
    return [
        {
            "item": outcome.item_id,
            "status": outcome.status,
            "model": outcome.model,
            "source": outcome.source,
            "repaired": outcome.repaired,
            "failure": outcome.failure,
            "verdict": outcome.verdict.model_dump(mode="json") if outcome.verdict else None,
        }
        for outcome in outcomes
    ]
