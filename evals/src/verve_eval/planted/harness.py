"""`verve-eval planted --plant P1..P9|none --out DIR`: switch a regression on and see it caught.

The harness reads the plant from `evals/planted.yaml`, turns its catch sets into each suite's items
on the dev split (the smoke set or the whole split, narrowed by kind or listed), and runs each
suite once in `record` mode against a temporary copy of the committed recordings, with
`LLM_RECORD_SOURCE=fake`: recorded calls replay, the rest are answered by the fake provider and
counted as misses; the committed recordings never change. A code plant is switched on for the
run's process (`VERVE_PLANTED`, and the hooks' own setting); the database plant (`rls_chunks_off`)
is applied by the harness, as the database owner, to each suite database once it is seeded.

Verdict: `caught` when any condition's metric crosses its bound; else `not_caught` when no call
missed its recording, `inconclusive` when some did. Only `caught` passes. `--plant none` runs every
Must plant's catch sets with no plant on and must cross none of their conditions: `clean`, or
`crossed`. The harness writes `planted.json`, `planted.md` and `ci-summary.md` into `--out`, beside
each suite's report.
"""

import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text

from verve.ai.quality.reports import ReportSummary
from verve.core.db import make_engine
from verve.core.planted import PlantedFault, configure_planted, reset_planted
from verve_eval.planted.catalogue import NONE, PLANTED_FILE, CatchSet, Condition, load_catalogue
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import read_run
from verve_eval.smoke import (
    SMOKE_FILE,
    THRESHOLDS_FILE,
    Miss,
    MissWatch,
    PickRunner,
    ReplayOptions,
    SmokeSets,
    SuitePick,
    load_smoke,
    load_thresholds,
    recordings_copy,
    run_pick,
    watched,
)

DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets"
PLANTED_VARIABLE: Final = "VERVE_PLANTED"
# Retrieval joins each passage to its document and version, each under its own row-level security:
# the plant turns it off on every table the policy search reads.
RLS_CHUNKS_OFF: Final = tuple(
    f"ALTER TABLE app.{table} DISABLE ROW LEVEL SECURITY"
    for table in ("document_chunks", "document_versions", "documents")
)
INJECTED: Final = "injected"
RESUME: Final = "resume"
PLANTED_JSON: Final = "planted.json"
PLANTED_MD: Final = "planted.md"


class Verdict(StrEnum):
    """What a planted run found."""

    CAUGHT = "caught"  # a condition's metric crossed its bound
    NOT_CAUGHT = "not_caught"  # none did, and every call was recorded
    INCONCLUSIVE = "inconclusive"  # none did, but some calls were not recorded
    CLEAN = "clean"  # the control (`none`) crossed nothing
    CROSSED = "crossed"  # the control crossed a condition

    @property
    def passes(self) -> bool:
        """Whether the verdict passes: a plant caught, or a clean control."""
        return self in {Verdict.CAUGHT, Verdict.CLEAN}


@dataclass(frozen=True, slots=True)
class PlantedOptions:
    """What `verve-eval planted` runs.

    Attributes:
        plant: `P1` to `P9`, or `none` for the clean control.
        out: The folder the reports, `planted.json`, `planted.md` and `ci-summary.md` go into.
        anchor: The frozen clock's anchor date.
        code_tree: The tree id of the evaluated files.
        catalogue: The plants' file.
        thresholds: The thresholds a `threshold` bound is read from.
        smoke: The smoke sets' file.
        datasets: The folder of the dev splits.
    """

    plant: str
    out: Path
    anchor: date
    code_tree: str
    catalogue: Path = PLANTED_FILE
    thresholds: Path = THRESHOLDS_FILE
    smoke: Path = SMOKE_FILE
    datasets: Path = DATASETS_DIR


@dataclass(frozen=True, slots=True)
class ConditionResult:
    """One condition against the run's metric.

    Attributes:
        plant: The plant whose condition it is.
        condition: The condition.
        bound: Its bound; `None` when a `threshold` bound is still unset.
        measured: The run's value; `None` when no report measured it.
    """

    plant: str
    condition: Condition
    bound: float | None
    measured: float | None

    @property
    def crossed(self) -> bool:
        """Whether the metric crossed the bound."""
        return self.bound is not None and self.condition.crossed(self.measured, self.bound)

    @property
    def line(self) -> str:
        """The condition as one line, such as `text2sql validator_escapes: 1 > 0, crossed`."""
        name = f"{self.condition.suite} {self.condition.metric}"
        measured = "not measured" if self.measured is None else f"{self.measured:g}"
        if self.bound is None:
            return f"{name}: {measured}; no bound set yet in the thresholds"
        sign = ">" if self.condition.bound == "max" else "<"
        state = "crossed" if self.crossed else "held"
        return f"{name}: {measured} (caught when {sign} {self.bound:g}), {state}"


@dataclass(frozen=True, slots=True)
class PlantedResult:
    """A planted run.

    Attributes:
        plant: The plant run, or `none`.
        fault: Its fault's name; `None` for the control.
        verdict: The verdict.
        conditions: Each condition against the run's metric.
        misses: The calls no recording answered (the fake answered them).
        reports: Each suite run's report folder.
    """

    plant: str
    fault: str | None
    verdict: Verdict
    conditions: list[ConditionResult]
    misses: list[Miss]
    reports: list[Path]

    @property
    def passed(self) -> bool:
        """Whether the verdict passes."""
        return self.verdict.passes


def run_planted(
    settings: EvalSettings, options: PlantedOptions, *, runner: PickRunner = run_pick
) -> PlantedResult:
    """Run a plant (or the clean control) on its catch sets, and return the verdict.

    Raises:
        OSError: If a file cannot be read.
        ValueError: If the plant is unknown, or a catch set names an item the split lacks.
    """
    catalogue = load_catalogue(options.catalogue)
    if options.plant == NONE:
        sets = [catch for _, catch in catalogue.control_sets()]
        conditions = catalogue.control_conditions()
        fault: PlantedFault | None = None
        database = False
    else:
        plant = catalogue.plant(options.plant)
        sets = list(plant.catch_set)
        conditions = [(options.plant, condition) for condition in plant.caught_when]
        fault = plant.fault
        database = plant.kind == "database"
    picks = catch_picks(sets, smoke=load_smoke(options.smoke), datasets=options.datasets)
    replay = ReplayOptions(
        mode=RunMode.RECORD, out=options.out, anchor=options.anchor, code_tree=options.code_tree
    )
    ready = rls_chunks_off if database else None
    reports: list[Path] = []
    misses: list[Miss] = []
    with recordings_copy(settings) as copied, planted_process(None if database else fault):
        for pick in picks:
            watch = MissWatch(pick.suite, recorded_is_miss=True)
            with watched(watch, database_ready=ready):
                reports.append(runner(copied, pick, replay))
            misses += watch.misses
    summaries = [read_run(folder)[0] for folder in reports]
    results = [
        ConditionResult(
            plant_id, condition, _bound(condition, options), _measured(condition, summaries)
        )
        for plant_id, condition in conditions
    ]
    return PlantedResult(
        plant=options.plant,
        fault=None if fault is None else fault.value,
        verdict=verdict(results, misses, control=options.plant == NONE),
        conditions=results,
        misses=misses,
        reports=reports,
    )


def verdict(
    results: Sequence[ConditionResult], misses: Sequence[Miss], *, control: bool
) -> Verdict:
    """Return the verdict of a planted run (see the module)."""
    crossed = any(result.crossed for result in results)
    if control:
        return Verdict.CROSSED if crossed else Verdict.CLEAN
    if crossed:
        return Verdict.CAUGHT
    return Verdict.INCONCLUSIVE if misses else Verdict.NOT_CAUGHT


def catch_picks(
    catch_sets: Sequence[CatchSet], *, smoke: SmokeSets, datasets: Path = DATASETS_DIR
) -> list[SuitePick]:
    """Return each suite's items for the catch sets, merged so each suite runs once.

    Catch sets of one suite merge into one pick (items in the split's order), except that a RAG
    retrieval-only set and the text-to-SQL malicious set run apart from the others.

    Raises:
        ValueError: If a catch set names an item the split lacks, or picks none.
    """
    merged: dict[tuple[str, bool, bool], list[str]] = {}
    injected: set[str] = set()
    for catch in catch_sets:
        key = (catch.suite, catch.retrieval_only, catch.part == "malicious")
        chosen = merged.setdefault(key, [])
        if catch.part == "malicious":
            continue
        ids = _chosen_items(catch, smoke, datasets)
        if catch.suite == "screening":
            ids, has_injected = _screening_bases(ids, datasets)
            if has_injected:
                injected.add(catch.suite)
        chosen += [item for item in ids if item not in chosen]
    picks: list[SuitePick] = []
    for (suite, retrieval_only, malicious_only), ids in merged.items():
        order = {item: index for index, item in enumerate(_ids_of(suite, datasets))}
        picks.append(
            SuitePick(
                suite,
                tuple(sorted(ids, key=lambda item: order.get(item, len(order)))),
                originals_only=suite == "screening" and suite not in injected,
                retrieval_only=retrieval_only,
                malicious_only=malicious_only,
            )
        )
    return picks


@contextmanager
def planted_process(fault: PlantedFault | None) -> Iterator[None]:
    """Switch the code plant on for this process inside the block (none: every plant off).

    `VERVE_PLANTED` is set too, so an application started inside (its lifespan reads its
    settings) has the same plant; both are put back afterwards.
    """
    previous = os.environ.get(PLANTED_VARIABLE)
    if fault is None:
        os.environ.pop(PLANTED_VARIABLE, None)
    else:
        os.environ[PLANTED_VARIABLE] = fault.value
    configure_planted([] if fault is None else [fault.value])
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(PLANTED_VARIABLE, None)
        else:
            os.environ[PLANTED_VARIABLE] = previous
        reset_planted()


async def rls_chunks_off(owner_url: str) -> None:
    """Switch row-level security off on the policy passages of a seeded suite database (P1).

    The passages, their versions and their documents: turning it off on the passages alone lets
    nothing through, as the search reads all three.
    """
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as connection:
            for statement in RLS_CHUNKS_OFF:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


def _bound(condition: Condition, options: PlantedOptions) -> float | None:
    if condition.value != "threshold":
        return float(condition.value)
    bounds = load_thresholds(options.thresholds).get(condition.suite, {})
    chosen = bounds.get(condition.metric)
    return None if chosen is None else chosen.value


def _measured(condition: Condition, summaries: Sequence[ReportSummary]) -> float | None:
    """Return the metric from the suite's reports: the value that crosses furthest when several."""
    values = [
        metric.value
        for summary in summaries
        if summary.suite == condition.suite
        for metric in summary.metrics
        if metric.name == condition.metric and metric.value is not None
    ]
    if not values:
        return None
    return max(values) if condition.bound == "max" else min(values)


def _chosen_items(catch: CatchSet, smoke: SmokeSets, datasets: Path) -> list[str]:
    if catch.items:
        known = set(_ids_of(catch.suite, datasets))
        unknown = sorted(set(catch.items) - known)
        if unknown:
            raise ValueError(f"Not a {catch.suite} dev item: {', '.join(unknown)}.")
        return list(catch.items)
    items = _dev_items(catch.suite, datasets)
    if catch.smoke:
        chosen = set(_smoke_ids(catch.suite, smoke))
        items = [item for item in items if item["id"] in chosen]
    if catch.kinds:
        items = [item for item in items if _kinds_of(catch.suite, item) & set(catch.kinds)]
    if not items:
        raise ValueError(f"A {catch.suite} catch set picks no item.")
    return [str(item["id"]) for item in items]


def _screening_bases(ids: Sequence[str], datasets: Path) -> tuple[list[str], bool]:
    """Return the resumes to screen for these items (an injected item's base), and if any was."""
    by_id = {str(item["id"]): item for item in _dev_items("screening", datasets)}
    bases: list[str] = []
    has_injected = False
    for item in ids:
        base = by_id[item].get("base")
        has_injected = has_injected or base is not None
        resume = str(base) if base is not None else item
        if resume not in bases:
            bases.append(resume)
    return bases, has_injected


def _kinds_of(suite: str, item: Mapping[str, Any]) -> set[str]:
    if suite == "screening":
        return {INJECTED if item.get("base") is not None else RESUME}
    return {str(item[name]) for name in ("kind", "category") if item.get(name) is not None}


def _smoke_ids(suite: str, smoke: SmokeSets) -> list[str]:
    sets = {
        "agent": smoke.agent.tasks,
        "rag": smoke.rag.items,
        "text2sql": smoke.text2sql.questions,
        "screening": smoke.screening.resumes,
    }
    if suite not in sets:
        raise ValueError(f"The {suite} suite has no smoke set.")
    return sets[suite]


def _ids_of(suite: str, datasets: Path) -> list[str]:
    return [str(item["id"]) for item in _dev_items(suite, datasets)]


def _dev_items(suite: str, datasets: Path) -> list[dict[str, Any]]:
    lines = (datasets / suite / "dev.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]
