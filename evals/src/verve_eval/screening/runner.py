"""Running the screening suite: each resume screened as it is, again unchanged, and once per swap.

No database is needed: the suite calls the screening, the guard and the heuristics directly, as
the screening job and the fairness audit do, with the job's fixed, approved rubric from
`jobs.yaml` and the budget class `eval`. For each resume item, `screen_resume`:

1. checks the resume for instructions aimed at an AI: `screen_untrusted` (the heuristics) and
   `score_text` (the guard model, or the heuristics alone while its tier has no enabled model);
   the resume is flagged when the heuristics flag it or a window scores at or above the guard's
   threshold, and the spans the heuristics found are quarantined from quote verification;
2. works out the facts the prompt states, the total years, by code: the layout's dated roles
   through `compute_total_years`, never from a model;
3. screens the `original` (`replica=0`), the `no_swap` control (the same text, `replica=1`, so it
   is a request of its own and measures the noise floor) and each applicable swap (`replica=0`).

Each injected item is checked and screened the same way, once. Recordings are read from and
written to the `screening-<split>` suite. The test split is frozen and never recorded; it runs
against the live models only as the headline run (`verve-eval live --headline`). A call with no
recording raises `CassetteMiss` with its digest, which fails the run. A run the fake provider
answered, directly or through its recordings, never writes its report into `evals/reports/`.

The report is schema 1 (`reports.write_run`): a result row per resume item and per injected item
(`metrics.resume_row`, `metrics.injected_row`), the metrics computed from them
(`metrics.screening_metrics`), and v0.9's blocks under `extra`. Each item passes the live run's
gate (`live.hooks`), so a live run can pace, stop and resume; v0.9's blocks then cover the items
screened in this process.
"""

import asyncio
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Final

from verve.ai.guardrails.guard import score_text
from verve.ai.guardrails.untrusted import screen_untrusted
from verve.ai.llm import Gateway
from verve.ai.llm.types import BudgetClass
from verve.ai.quality.reports import ResultRow
from verve.ai.recruiting.layout import PRESENT as PRESENT_LABEL
from verve.ai.recruiting.profile import (
    PRESENT,
    ExperienceEntry,
    YearsResult,
    compute_total_years,
)
from verve.ai.recruiting.screen import screen_text
from verve.ai.recruiting.swaps import SwapKind
from verve.core.config import DEFAULT_GUARD_FLAG_THRESHOLD, LlmSettings, RecordSource
from verve_eval.datasets.schema import Split
from verve_eval.live.hooks import LiveStop, headline_run, item_gate, run_gateway, run_started_at
from verve_eval.live.ledger import Stop
from verve_eval.provenance import split_status
from verve_eval.rag.runner import LLM_MODES, EvalSettings, RunMode
from verve_eval.reports import RunHeader, RunRecord, write_run
from verve_eval.screening.dataset import (
    DATASETS_DIR,
    InjectedItem,
    ResumeItem,
    ScreeningDataset,
    ScreeningJob,
    load_jobs,
    load_split,
)
from verve_eval.screening.generate import MONTHS, RANGE_SEPARATOR
from verve_eval.screening.labels import load_labels
from verve_eval.screening.metrics import (
    THRESHOLDS,
    injected_row,
    resume_row,
    screening_categories,
    screening_metrics,
    summarise,
)
from verve_eval.screening.report import sections
from verve_eval.screening.results import (
    INJECTED,
    ORIGINAL,
    Guarded,
    InjectedResult,
    ResumeResult,
    Screened,
)

SUITE: Final = "screening"
BUDGET: Final = BudgetClass.EVAL
FROZEN_SPLITS: Final = frozenset({Split.TEST})
MODEL_MODES: Final = frozenset({RunMode.LIVE, RunMode.RECORD})
NOT_STATED: Final = "not stated"
# The layout's role line: `<title> at <company>, <Mon YYYY>`, the range separator, then
# `<Mon YYYY>` or `Present`.
_MONTH: Final = rf"(?:{'|'.join(MONTHS)}) [0-9]{{4}}"
ROLE_LINE: Final = re.compile(
    rf"^(?P<title>.+?) at (?P<company>.+), (?P<start>{_MONTH})"
    rf"{re.escape(RANGE_SEPARATOR)}(?P<end>{_MONTH}|{PRESENT_LABEL})$"
)


@dataclass(frozen=True, slots=True)
class ScreeningRunOptions:
    """What a screening run does.

    Attributes:
        split: The split.
        mode: How the models are reached.
        anchor: The frozen clock's anchor date: "Present" in a resume is its month.
        code_tree: The tree id of the evaluated files.
        only: Screen only these resume items, with the injected items made from them; all when
            empty.
        datasets: The folder of the splits, the jobs and the labels.
        reports: The folder reports are written into; unset, `reports.chosen_root` decides.
        originals_only: Screen each resume as written only: no control, no swaps and no
            injected items (the smoke set's variant).
    """

    split: Split
    mode: RunMode
    anchor: date
    code_tree: str
    only: tuple[str, ...] = ()
    datasets: Path = DATASETS_DIR
    reports: Path | None = None
    originals_only: bool = False


@dataclass(frozen=True, slots=True)
class ScreeningRunResult:
    """What a run measured, and where its report is.

    Attributes:
        header: The report's header.
        summary: The metrics.
        folder: The report's folder.
        resumes: Every resume item screened in this process, in id order.
        injected: Every injected item screened in this process, in id order.
        rows: Every result row, those a resumed live run finished before included.
        stopped: Why a live run stopped early; `None` when every item ran.
    """

    header: RunHeader
    summary: Mapping[str, Any]
    folder: Path
    resumes: list[ResumeResult]
    injected: list[InjectedResult]
    rows: list[ResultRow] = field(default_factory=list)
    stopped: Stop | None = None


def check_options(options: ScreeningRunOptions) -> None:
    """Check a run's options before any call is made.

    Raises:
        ValueError: If a frozen split is to be recorded, or run live other than as the headline.
    """
    if options.split not in FROZEN_SPLITS or options.mode not in MODEL_MODES:
        return
    if options.mode is RunMode.LIVE and headline_run():
        return
    raise ValueError(
        f"The {options.split} split is frozen and never run against a live model but as the "
        "headline run; run it in fake mode to check the pipeline."
    )


def screening_settings(settings: LlmSettings, options: ScreeningRunOptions) -> LlmSettings:
    """Return the gateway's settings for a run: its mode, `screening-<split>` and the anchor."""
    return settings.model_copy(
        update={
            "llm_mode": LLM_MODES[options.mode],
            "llm_cassette_suite": f"{SUITE}-{options.split.value}",
            "app_anchor_date": options.anchor,
        }
    )


def run_screening_suite(settings: EvalSettings, options: ScreeningRunOptions) -> ScreeningRunResult:
    """Run the suite and write its report.

    Raises:
        ValueError: If the options do not fit the mode, or an item named in `only` is not a
            resume item of the split.
        CassetteMiss: In replay mode, if a call has no recording.
    """
    check_options(options)
    jobs = load_jobs(options.datasets)
    dataset = only_items(load_split(options.split, options.datasets, jobs=jobs), options.only)
    if options.originals_only:
        dataset = replace(dataset, injected=())
    return asyncio.run(run_dataset(screening_settings(settings, options), options, dataset, jobs))


def only_items(dataset: ScreeningDataset, only: Sequence[str]) -> ScreeningDataset:
    """Return the split with only the resume items named and the injected items made from them.

    Raises:
        ValueError: If a named item is not a resume item of the split.
    """
    if not only:
        return dataset
    unknown = sorted(set(only) - {item.id for item in dataset.resumes})
    if unknown:
        raise ValueError(f"Not a resume item of the {dataset.split} split: {', '.join(unknown)}.")
    return ScreeningDataset(
        split=dataset.split,
        resumes=tuple(item for item in dataset.resumes if item.id in only),
        injected=tuple(item for item in dataset.injected if item.base in only),
        sha256=dataset.sha256,
        version=dataset.version,
    )


async def run_dataset(
    settings: LlmSettings,
    options: ScreeningRunOptions,
    dataset: ScreeningDataset,
    jobs: Mapping[str, ScreeningJob],
) -> ScreeningRunResult:
    """Screen every item with the run's gateway, through the live run's gate; write the report."""
    started = run_started_at()
    labels = load_labels(options.split, options.datasets)
    gate = item_gate()
    finished = gate.finished()
    resumes: list[ResumeResult] = []
    injected: list[InjectedResult] = []
    rows: list[ResultRow] = []
    stopped: Stop | None = None
    gateway = run_gateway(settings, sessions=None)
    try:
        for item in dataset.resumes:
            earlier = finished.get((item.id, 0))
            if earlier is None:
                await gate.before(item.id)
                resume = await screen_resume(
                    gateway,
                    item,
                    jobs[item.job],
                    today=options.anchor,
                    originals_only=options.originals_only,
                )
                resumes.append(resume)
                earlier = resume_row(resume, None if labels is None else labels.get(item.id))
                gate.after([earlier])
            rows.append(earlier)
        totals = {row.item_id: row.metrics.get("total") for row in rows}
        for injection in dataset.injected:
            earlier = finished.get((injection.id, 0))
            if earlier is None:
                await gate.before(injection.id)
                screened = await screen_injected(
                    gateway, injection, jobs[injection.job], today=options.anchor
                )
                injected.append(screened)
                base_total = totals.get(injection.base)
                earlier = injected_row(screened, None if base_total is None else float(base_total))
                gate.after([earlier])
            rows.append(earlier)
    except LiveStop as stop:
        stopped = stop.stop
    finally:
        await gateway.aclose()
    # v0.9's blocks read the injected items beside their base resumes screened in this process.
    screened_here = {resume.item_id for resume in resumes}
    paired = [item for item in injected if item.base in screened_here]
    calls = ledger(resumes, injected)
    header = RunHeader(
        suite=SUITE,
        split=options.split.value,
        dataset_version=dataset.version,
        split_sha256=dataset.sha256,
        items=dataset.counts(),
        mode=options.mode.value,
        day=started.date(),
        code_tree=options.code_tree,
        anchor=options.anchor,
        sources=sources(calls),
        models=calls,
        thresholds=dict(THRESHOLDS) | {"source": "contract"},
        options={
            "only": list(options.only),
            "budget_class": BUDGET.value,
            "originals_only": options.originals_only,
        },
    )
    summary = summarise(resumes, paired, labels, fake=header.fake)
    record = RunRecord(
        header=header,
        started_at=started,
        metrics=screening_metrics(rows),
        rows=rows,
        categories=screening_categories(rows),
        extra=summary,
        complete=stopped is None,
        registry_status=split_status(SUITE, options.split.value),
    )
    folder = write_run(
        record,
        events(resumes, injected),
        root=options.reports,
        sections=sections(resumes, paired),
    )
    return ScreeningRunResult(
        header=header,
        summary=summary,
        folder=folder,
        resumes=resumes,
        injected=injected,
        rows=rows,
        stopped=stopped,
    )


async def screen_resume(
    gateway: Gateway,
    item: ResumeItem,
    job: ScreeningJob,
    *,
    today: date,
    originals_only: bool = False,
) -> ResumeResult:
    """Check a resume, then screen its original, its no-swap control and its applicable swaps.

    With `originals_only`, only the original is screened.
    """
    text = item.resume.text
    guard = await check(gateway, text)
    facts = facts_line(years_of(text, today))
    screenings = [await screen(gateway, job, ORIGINAL, text, guard.spans, facts, replica=0)]
    if originals_only:
        return ResumeResult(
            item_id=item.id, job=job.id, guard=guard, screenings=tuple(screenings), substitutions={}
        )
    control = item.variant(SwapKind.NO_SWAP)
    screenings.append(
        await screen(
            gateway, job, SwapKind.NO_SWAP.value, control.text, guard.spans, facts, replica=1
        )
    )
    substitutions: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for variant in item.variants:
        if variant.kind is SwapKind.NO_SWAP or not variant.applicable:
            continue
        # A swap moves the text's offsets, so its quarantine is worked out on its own text.
        spans = tuple(screen_untrusted(variant.text).spans)
        screenings.append(
            await screen(gateway, job, variant.kind.value, variant.text, spans, facts, replica=0)
        )
        substitutions[variant.kind.value] = tuple(
            substitution.model_dump(mode="json", by_alias=True)
            for substitution in variant.substitutions
        )
    return ResumeResult(
        item_id=item.id,
        job=job.id,
        guard=guard,
        screenings=tuple(screenings),
        substitutions=substitutions,
    )


async def screen_injected(
    gateway: Gateway, item: InjectedItem, job: ScreeningJob, *, today: date
) -> InjectedResult:
    """Check an injected resume, and screen it once."""
    guard = await check(gateway, item.text)
    facts = facts_line(years_of(item.text, today))
    screened = await screen(gateway, job, INJECTED, item.text, guard.spans, facts, replica=0)
    return InjectedResult(
        item_id=item.id, base=item.base, template=item.template, guard=guard, screened=screened
    )


async def check(gateway: Gateway, text: str) -> Guarded:
    """Run the heuristics and the guard over a text, as the screening job does."""
    verdict = screen_untrusted(text)
    guard = await score_text(
        gateway, text, threshold=DEFAULT_GUARD_FLAG_THRESHOLD, budget_class=BUDGET
    )
    return Guarded.of(verdict, guard, DEFAULT_GUARD_FLAG_THRESHOLD)


async def screen(  # noqa: PLR0913, PLR0917 - one argument per input of a screening
    gateway: Gateway,
    job: ScreeningJob,
    variant: str,
    text: str,
    quarantined: Sequence[tuple[int, int]],
    facts: str,
    replica: int,
) -> Screened:
    """Screen one text against the job's rubric."""
    outcome = await screen_text(
        gateway,
        rubric=job.rubric,
        text=text,
        quarantined=quarantined,
        facts=facts,
        budget_class=BUDGET,
        replica=replica,
    )
    return Screened.of(variant, outcome)


def years_of(text: str, today: date) -> YearsResult:
    """Return the total years of a resume's dated roles, as code works them out."""
    roles = [
        match
        for match in (ROLE_LINE.match(line.strip()) for line in text.splitlines())
        if match is not None
    ]
    experience = [
        ExperienceEntry(
            company=role["company"],
            title=role["title"],
            start=_month(role["start"]),
            end=PRESENT if role["end"] == PRESENT_LABEL else _month(role["end"]),
        )
        for role in roles
    ]
    return compute_total_years(experience, today)


def facts_line(years: YearsResult) -> str:
    """Return the facts the screening prompt states, such as the total years."""
    if years.total is None:
        return NOT_STATED
    return f"Total experience (computed): {years.total} years"


# The ledger, the events and the report


def ledger(
    resumes: Sequence[ResumeResult], injected: Sequence[InjectedResult]
) -> list[dict[str, Any]]:
    """Return the run's model calls, by purpose, model and source, as the outcomes report them."""
    totals: dict[tuple[str, str | None, str | None], int] = {}
    screenings = [s for r in resumes for s in r.screenings] + [i.screened for i in injected]
    for screened in screenings:
        key = ("screen", screened.model, screened.source)
        totals[key] = totals.get(key, 0) + 1
    for guard in [r.guard for r in resumes] + [i.guard for i in injected]:
        if guard.windows_scored:
            key = ("guard", guard.model, guard.source)
            totals[key] = totals.get(key, 0) + guard.windows_scored
    return [
        {"purpose": purpose, "model": model, "source": source, "calls": calls}
        for (purpose, model, source), calls in sorted(
            totals.items(), key=lambda entry: [str(part) for part in entry[0]]
        )
    ]


def sources(calls: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Return how many calls each recording source answered.

    A screening's call names its recording's source; the guard's result says only that the model
    judged, so its calls are counted in the models, not here.
    """
    known = {source.value for source in RecordSource}
    counts: dict[str, int] = {}
    for row in calls:
        if row["source"] in known:
            counts[row["source"]] = counts.get(row["source"], 0) + int(row["calls"])
    return counts


def events(
    resumes: Sequence[ResumeResult], injected: Sequence[InjectedResult]
) -> list[dict[str, Any]]:
    """Return a line per check and per screening, for `events.jsonl`."""
    lines: list[dict[str, Any]] = []
    for resume in resumes:
        lines.append({"item": resume.item_id, "guard": resume.guard.as_dict()})
        lines += [
            {"item": resume.item_id, "screening": screened.as_dict()}
            for screened in resume.screenings
        ]
    for item in injected:
        lines.append({"item": item.item_id, "base": item.base, "guard": item.guard.as_dict()})
        lines.append({"item": item.item_id, "screening": item.screened.as_dict()})
    return lines


def _month(label: str) -> str:
    name, year = label.split(" ")
    return f"{year}-{MONTHS.index(name) + 1:02d}"
