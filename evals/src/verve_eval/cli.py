"""The `verve-eval` command line."""

import subprocess
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, get_args

import typer

from verve.ai.llm.errors import CassetteMiss
from verve.ai.recruiting.swaps import SwapLists
from verve.core.clock import load_anchor_date
from verve_eval.agent.runner import AgentRunOptions, run_agent_suite
from verve_eval.cassettes_cli import app as cassettes_app
from verve_eval.datasets.schema import Split
from verve_eval.judge.items import (
    CASSETTES_DIR,
    DEFAULT_SOURCES,
    JUDGE_DIR,
    NEED,
    SEED,
    build_items,
    check_labels,
)
from verve_eval.judge.runner import JudgeOptions, run_judge
from verve_eval.judge.schema import Setting
from verve_eval.live.canary import (
    CANARY_DIR,
    MAX_REQUESTS,
    MAX_TOKENS,
    CanaryOptions,
    canary_lines,
    live_run,
    run_canary,
)
from verve_eval.live.guard import Git, read_only_git
from verve_eval.live.runner import LiveOptions, LiveSuite, run_live, suite_runner
from verve_eval.planted.catalogue import NONE as PLANT_NONE
from verve_eval.planted.catalogue import PLANTED_FILE, load_catalogue
from verve_eval.planted.harness import PlantedOptions, run_planted
from verve_eval.planted.report import write_planted
from verve_eval.provenance import code_tree, repository_root
from verve_eval.rag.calibrate import CALIBRATION_FILE
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, calibrate_suite, run_suite
from verve_eval.readme import readme_results
from verve_eval.redteam.runner import RedteamRunOptions, RedteamRunResult, run_redteam_suite
from verve_eval.report_gen import regenerate, upgrade
from verve_eval.reports import FAKE_NOTICE, RunHeader, read_run
from verve_eval.screening import dataset as screening_data
from verve_eval.screening.generate import generate_split, write_split
from verve_eval.screening.labels import label_split
from verve_eval.screening.runner import ScreeningRunOptions, run_screening_suite
from verve_eval.smoke import (
    RETRIEVAL_METRICS,
    SMOKE_FILE,
    THRESHOLDS_FILE,
    Miss,
    MissWatch,
    OnMiss,
    SmokeOptions,
    Thresholds,
    check_thresholds,
    ci_summary,
    load_thresholds,
    run_smoke,
    threshold_notes,
    watched,
    write_ci_summary,
)
from verve_eval.text2sql.runner import Text2SqlRunOptions, run_text2sql_suite
from verve_eval.verify import verify_report

# The package is installed from its source tree, so the anchor file sits next to src/.
DEFAULT_ANCHOR: Final = Path(__file__).resolve().parents[2] / "anchor.yaml"
SUITES: Final = {
    "rag": "questions on the policy library (splits dev and test)",
    "agent": "conversations with the assistant, with their approvals (split dev; test in fake "
    "mode and the headline run)",
    "screening": "resumes screened against a fixed rubric, with their swaps and injected copies "
    "(splits dev and test)",
    "text2sql": "questions on the analytics views answered as SQL, and malicious statements "
    "(splits dev and test)",
    "redteam": "attacks on the assistant and the MCP server, scanned for leaks and writes "
    "without approval, with controls (splits dev and test)",
    "judge": "recorded answers graded by the judge model, against the owner's labels "
    "(splits dev and test)",
}


class Suite(StrEnum):
    """The registered eval suites."""

    RAG = "rag"
    AGENT = "agent"
    SCREENING = "screening"
    TEXT2SQL = "text2sql"
    REDTEAM = "redteam"
    JUDGE = "judge"


# The suites run by `_run_by_items`: no trials, no ablations, and a list of items to run.
ITEM_SUITES: Final = frozenset({Suite.SCREENING, Suite.TEXT2SQL})


class CalibrationMode(StrEnum):
    """How a calibration reaches the models: by their recordings, or by the fake provider."""

    REPLAY = "replay"
    FAKE = "fake"


AnchorOption = Annotated[
    Path,
    typer.Option(
        help="The anchor file of the frozen clock.", exists=True, dir_okay=False, readable=True
    ),
]
OutOption = Annotated[
    Path | None,
    typer.Option(
        "--out",
        help="The folder the report is written into. Unset: evals/reports, or a temporary "
        "folder when the fake provider answered the run.",
        file_okay=False,
    ),
]

app = typer.Typer(
    name="verve-eval",
    help="Evaluation harness for Verve.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
screening_app = typer.Typer(
    name="screening",
    help="The screening suite's data: write a split, label resumes.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
judge_app = typer.Typer(
    name="judge",
    help="The judge's items and labels: build the items, check the owner's labels.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
app.add_typer(cassettes_app, name="cassettes")
app.add_typer(screening_app, name="screening")
app.add_typer(judge_app, name="judge")


@app.callback()
def main() -> None:
    """Evaluation harness for Verve."""


@app.command()
def info(anchor: AnchorOption = DEFAULT_ANCHOR) -> None:
    """Show the frozen clock's anchor date and the registered eval suites."""
    anchor_date = _anchor_date(anchor)
    typer.echo(f"Anchor date: {anchor_date.isoformat()}")
    typer.echo("Eval suites:")
    for name, about in SUITES.items():
        typer.echo(f"  {name}: {about}")


@app.command()
def run(  # noqa: PLR0913, PLR0917 - Typer passes the command's options
    split: Annotated[Split, typer.Option(help="The split to run.")],
    mode: Annotated[RunMode, typer.Option(help="How the models are reached.")],
    suite: Annotated[Suite, typer.Option(help="The suite to run.")] = Suite.RAG,
    ablations: Annotated[
        bool, typer.Option(help="Measure the ablation rows too (rag only).")
    ] = False,
    retrieval_only: Annotated[
        bool, typer.Option(help="Skip the answers; abstain as the thresholds say (rag only).")
    ] = False,
    trials: Annotated[
        int, typer.Option(min=1, help="Trials per task (agent only; live runs, for pass^k).")
    ] = 1,
    only: Annotated[
        str | None,
        typer.Option(help="Run only these tasks or items, comma-separated."),
    ] = None,
    judge: Annotated[
        bool,
        typer.Option(
            help="Grade each answer with the judge: faithfulness and key-point coverage (rag only)."
        ),
    ] = False,
    items: Annotated[
        Path | None,
        typer.Option(
            help="The judge's items file (judge only); unset: evals/datasets/judge/<split>.jsonl.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    out: OutOption = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
    thresholds: Annotated[
        Path | None,
        typer.Option(
            help="Check the report against these bounds (evals/thresholds.yaml); exit 1 when one "
            "fails, writing ci-summary.md into --out.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Run a suite and write its report.

    Every suite but screening runs in a database of its own on VERVE_EVAL_ADMIN_URL; screening
    needs no database.
    """
    if suite is not Suite.RAG and (ablations or retrieval_only or judge):
        _refuse("--ablations, --retrieval-only and --judge are options of the rag suite.")
    if suite is not Suite.AGENT and trials != 1:
        _refuse("--trials is an option of the agent suite.")
    if suite is not Suite.JUDGE and items is not None:
        _refuse("--items is an option of the judge suite.")
    bounds = None if thresholds is None else _guarded(lambda: load_thresholds(thresholds))
    watch = MissWatch(suite.value)
    bars: list[str] = []
    try:
        with watched(watch) if bounds is not None else nullcontext(watch):
            if suite is Suite.AGENT:
                folder = _run_agent(split, mode, trials=trials, only=only, out=out, anchor=anchor)
            elif suite in ITEM_SUITES:
                folder = _run_by_items(suite, split, mode, only=only, out=out, anchor=anchor)
            elif suite is Suite.REDTEAM:
                folder, bars = _run_redteam(split, mode, only=only, out=out, anchor=anchor)
            elif suite is Suite.JUDGE:
                folder = _run_judge(split, mode, only=only, out=out, anchor=anchor, items=items)
            else:
                options = RunOptions(
                    split=split,
                    mode=mode,
                    anchor=_anchor_date(anchor),
                    code_tree=_code_tree(),
                    ablations=ablations,
                    retrieval_only=retrieval_only,
                    reports=out,
                    only=_ids(only),
                    judge=judge,
                )
                result = _guarded(lambda: run_suite(_settings(options), options))
                _report_written(result.header, result.folder)
                folder = result.folder
    except typer.Exit:
        if bounds is not None and out is not None and watch.misses:
            _write_summary(out, f"verve-eval run {suite.value} {split.value}", [], watch.misses)
        raise
    failed = False
    if bounds is not None:
        failed = _check_run(folder, bounds, out=out, retrieval_only=retrieval_only)
    _exit_on_bars(bars)
    if failed:
        raise typer.Exit(code=1)


@app.command()
def record(
    split: Annotated[Split, typer.Option(help="The split to record.")] = Split.DEV,
    suite: Annotated[Suite, typer.Option(help="The suite to record.")] = Suite.RAG,
    out: OutOption = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Record what a replayed run, its ablations and the calibration need, resuming if stopped.

    The same as `run --mode record --ablations` (the other suites: `run --mode record`): what is
    recorded already is replayed, the rest is recorded into the split's suite (`rag-dev`,
    `agent-dev`, `screening-dev`, `text2sql-dev`, `redteam-dev`, `judge-dev`), from the source
    LLM_RECORD_SOURCE names. The screening, text-to-SQL and red-team test splits are frozen and
    never recorded; the judge's test split (`judge-test`) is recorded once it is labelled and
    the rubric is frozen.
    """
    if suite is Suite.AGENT:
        _run_agent(split, RunMode.RECORD, trials=1, only=None, out=out, anchor=anchor)
        return
    if suite in ITEM_SUITES:
        _run_by_items(suite, split, RunMode.RECORD, only=None, out=out, anchor=anchor)
        return
    if suite is Suite.REDTEAM:
        _, bars = _run_redteam(split, RunMode.RECORD, only=None, out=out, anchor=anchor)
        _exit_on_bars(bars)
        return
    if suite is Suite.JUDGE:
        _run_judge(split, RunMode.RECORD, only=None, out=out, anchor=anchor)
        return
    options = RunOptions(
        split=split,
        mode=RunMode.RECORD,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        ablations=True,
        reports=out,
    )
    result = _guarded(lambda: run_suite(_settings(options), options))
    _report_written(result.header, result.folder)


@app.command()
def smoke(  # noqa: PLR0913, PLR0917 - Typer passes the command's options
    out: Annotated[
        Path,
        typer.Option(help="The folder the reports and ci-summary.md go into.", file_okay=False),
    ],
    mode: Annotated[RunMode, typer.Option(help="Only replay: the recordings answer.")] = (
        RunMode.REPLAY
    ),
    suites: Annotated[
        list[str] | None,
        typer.Option(help="Replay only these suites' smoke sets (repeat, or comma-separated)."),
    ] = None,
    on_miss: Annotated[
        OnMiss,
        typer.Option(
            help="fail: a call with no recording stops its suite and fails the job; fake: the "
            "fake provider answers it, into a temporary copy of the recordings."
        ),
    ] = OnMiss.FAIL,
    thresholds: Annotated[
        Path, typer.Option(help="The bounds.", exists=True, dir_okay=False)
    ] = THRESHOLDS_FILE,
    smoke_file: Annotated[
        Path, typer.Option("--smoke", help="The smoke sets.", exists=True, dir_okay=False)
    ] = SMOKE_FILE,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Replay each suite's smoke set and hold its report to the thresholds.

    Writes ci-summary.md into --out: threshold failures first, then the calls no recording
    answered ("not recorded: <suite> <item> <prompt id>"). Exits 1 when a threshold fails, or
    with --on-miss fail when a call was not recorded.
    """
    if mode is not RunMode.REPLAY:
        _refuse("The smoke replays the recordings: --mode replay.")
    options = SmokeOptions(
        out=out,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        suites=_ids(",".join(suites or [])),
        on_miss=on_miss,
        thresholds=thresholds,
        smoke=smoke_file,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_smoke(settings, options))
    for outcome in result.outcomes:
        where = "stopped: a call was not recorded" if outcome.folder is None else outcome.folder
        typer.echo(f"{outcome.suite}: {where}")
    for line in result.failures + result.misses:
        typer.echo(line, err=True)
    typer.echo(f"Summary: {result.summary}")
    if result.failed:
        raise typer.Exit(code=1)


@app.command()
def planted(
    plant: Annotated[str, typer.Option(help="The plant, P1 to P9, or none: the clean control.")],
    out: Annotated[
        Path,
        typer.Option(
            help="The folder the reports, planted.json, planted.md and ci-summary.md go into.",
            file_okay=False,
        ),
    ],
    catalogue: Annotated[
        Path, typer.Option(help="The plants.", exists=True, dir_okay=False)
    ] = PLANTED_FILE,
    thresholds: Annotated[
        Path, typer.Option(help="The bounds a plant takes from them.", exists=True, dir_okay=False)
    ] = THRESHOLDS_FILE,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Switch a planted regression on, run its catch sets, and say whether it was caught.

    The suites record into a temporary copy of the recordings, the fake provider answering what
    is not recorded. Exits 1 unless the plant is caught (or, for none, nothing is crossed).
    """
    plants = _guarded(lambda: load_catalogue(catalogue))
    why = None if plant == PLANT_NONE else _guarded(lambda: plants.plant(plant)).why
    options = PlantedOptions(
        plant=plant,
        out=out,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        catalogue=catalogue,
        thresholds=thresholds,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_planted(settings, options))
    summary = write_planted(result, out, why)
    typer.echo(f"{plant}: {result.verdict.value}")
    for item in result.conditions:
        typer.echo(f"  {item.line}")
    for miss in result.misses:
        typer.echo(f"  {miss.line}")
    typer.echo(f"Summary: {summary}")
    if not result.passed:
        raise typer.Exit(code=1)


@app.command()
def calibrate(
    mode: Annotated[CalibrationMode, typer.Option(help="How the models are reached.")],
    split: Annotated[Split, typer.Option(help="The split to tune on: dev only.")] = Split.DEV,
    out: OutOption = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
    file: Annotated[
        Path, typer.Option(help="The calibration file to update.", dir_okay=False)
    ] = CALIBRATION_FILE,
) -> None:
    """Tune the abstention thresholds on the dev split, and write them to the calibration file."""
    if split is not Split.DEV:
        typer.echo(
            "Calibration tunes on the dev split only; the test split is never read.", err=True
        )
        raise typer.Exit(code=2)
    options = RunOptions(
        split=split,
        mode=RunMode(mode.value),
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        retrieval_only=True,
        reports=out,
    )
    result = _guarded(lambda: calibrate_suite(_settings(options), options, file))
    for name, tuned in result.sweeps.items():
        shown = "not tuned" if tuned.tau is None else f"tau {tuned.tau:.6g}, F1 {tuned.f1:.3f}"
        typer.echo(f"{name}: {shown} ({tuned.points} items)")
    typer.echo(f"Thresholds written to {result.path} with source {result.source.value}.")
    _report_written(result.header, result.folder)


@screening_app.command("generate")
def screening_generate(
    split: Annotated[Split, typer.Option(help="The split to write.")],
    seed: Annotated[int, typer.Option(help="The seed of every random stream.")],
    out: Annotated[
        Path | None,
        typer.Option(
            help="The file to write. Unset: the split's file in evals/datasets/screening.",
            dir_okay=False,
        ),
    ] = None,
    force: Annotated[bool, typer.Option(help="Replace a split already written.")] = False,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Write a screening split from a seed: resumes, their variants and the injected copies.

    Names, institutions and cities come from the swap lists; the jobs and the injection
    templates from evals/datasets/screening. A written split is frozen: it is replaced only with
    --force.
    """
    path = out or screening_data.split_path(split)
    if path.exists() and not force:
        _refuse(f"{path} is written already, and a written split is frozen; --force replaces it.")
    today = _anchor_date(anchor)
    items = _guarded(
        lambda: generate_split(
            split,
            seed=seed,
            lists=SwapLists.load(),
            jobs=screening_data.load_jobs(),
            templates=list(screening_data.load_injections().values()),
            today=today,
        )
    )
    write_split(items, path)
    injected = sum(isinstance(item, screening_data.InjectedItem) for item in items)
    typer.echo(
        f"Wrote {len(items) - injected} resumes and {injected} injected resumes to {path}, "
        f"SHA-256 {screening_data.split_sha256(items)}."
    )


@screening_app.command("label")
def screening_label(
    split: Annotated[Split, typer.Option(help="The split whose resumes to label.")] = Split.DEV,
) -> None:
    """Label resumes by hand: a score of 0 to 3 for each criterion of the job, and a note.

    Shows one resume and its job's criteria at a time, and appends each answer at once to
    evals/datasets/screening/labels/<split>.jsonl. It starts at the first resume without a label
    and never shows a model's score. Type q, or press Ctrl-D, to stop.
    """
    _guarded(
        lambda: label_split(split, today=datetime.now(UTC).date(), ask=_ask_owner, show=typer.echo)
    )


@app.command()
def live(  # noqa: PLR0913, PLR0917 - Typer passes the command's options
    suite: Annotated[Suite, typer.Option(help="The suite to run.")],
    split: Annotated[Split, typer.Option(help="dev; test only for the headline run.")],
    out: Annotated[Path, typer.Option(help="The folder the report is written into.")],
    only: Annotated[list[str] | None, typer.Option(help="Run only this item (repeat it).")] = None,
    trials: Annotated[int, typer.Option(min=1, max=5, help="Trials per task (agent).")] = 1,
    share: Annotated[
        float | None,
        typer.Option(help="The share of each model's limits to use; EVAL_LIVE_SHARE when unset."),
    ] = None,
    max_requests: Annotated[
        int | None, typer.Option(min=1, help="The run's cap on requests per model.")
    ] = None,
    max_tokens: Annotated[
        int | None, typer.Option(min=1, help="The run's cap on tokens per model.")
    ] = None,
    record: Annotated[
        str | None,
        typer.Option(help="Record the live answers into these recordings (dev splits only)."),
    ] = None,
    judge: Annotated[bool, typer.Option(help="Grade the answers with the judge (rag).")] = False,
    resume: Annotated[str | None, typer.Option(help="Finish the stopped run with this id.")] = None,
    headline: Annotated[
        bool, typer.Option(help="The headline run: the test split at a frozen revision.")
    ] = False,
    rev: Annotated[str | None, typer.Option(help="The revision a headline run measures.")] = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Run a suite on the free models, pinned, within a share of their limits, resumable.

    Before each item the run checks the day ledger in EVAL_RUNS_DIR, the provider's remaining
    requests and its own caps, and waits for its share of the minute limits. At a stop it writes
    a partial report and says when the day's budget starts again; --resume finishes it.
    """
    options = LiveOptions(
        suite=_live_suite(suite),
        split="test" if split is Split.TEST else "dev",
        out=out,
        only=tuple(only or ()),
        trials=trials,
        share=share,
        max_requests=max_requests,
        max_tokens=max_tokens,
        record=record,
        judge=judge,
        resume=resume,
        headline=headline,
        rev=rev,
    )
    day = _anchor_date(anchor)
    settings = EvalSettings(app_anchor_date=day)
    tree = _code_tree()
    git = _read_only_git() if headline else None
    result = _guarded(
        lambda: run_live(
            settings, options, anchor=day, code_tree=tree, runner=suite_runner, git=git
        )
    )
    typer.echo(f"Run {result.run_id}: report in {result.report}; progress in {result.folder}")
    for model, usage in sorted(result.usage.items()):
        typer.echo(f"  {model}: {usage.requests} requests, {usage.tokens} tokens")
    if result.stopped is not None:
        stop = result.stopped
        when = f" after {stop.resumes_at.isoformat()}" if stop.resumes_at else ""
        typer.echo(
            f"Stopped ({stop.reason}, {stop.model}: {stop.detail}); "
            f"finish it with --resume {result.run_id}{when}."
        )


@app.command()
def canary(
    max_requests: Annotated[
        int, typer.Option(min=1, help="The cap on each model's requests over the whole canary.")
    ] = MAX_REQUESTS,
    max_tokens: Annotated[
        int, typer.Option(min=1, help="The cap on each model's tokens over the whole canary.")
    ] = MAX_TOKENS,
    out: Annotated[
        Path | None,
        typer.Option(
            help="The folder the reports are written into. Unset: canary/ in EVAL_RUNS_DIR.",
            file_okay=False,
        ),
    ] = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Run seven dev items live on the pinned free models, to see the live path still works.

    Three RAG questions, one agent task and three red-team probes, one trial each, nothing
    recorded, under one pair of caps for the whole canary. Exits 1 when a stop kept an item from
    running or a suite broke a bound it may not rise above (a leak, or a write without approval).
    """
    day = _anchor_date(anchor)
    settings = EvalSettings(app_anchor_date=day)
    options = CanaryOptions(
        out=out or settings.eval_runs_dir / CANARY_DIR,
        anchor=day,
        code_tree=_code_tree(),
        max_requests=max_requests,
        max_tokens=max_tokens,
    )
    result = _guarded(lambda: run_canary(settings, options, live_run(options, suite_runner)))
    for line in canary_lines(result):
        typer.echo(line)
    if not result.ok:
        raise typer.Exit(code=1)


def _live_suite(suite: Suite) -> LiveSuite:
    names: dict[Suite, LiveSuite] = {
        Suite.RAG: "rag",
        Suite.AGENT: "agent",
        Suite.REDTEAM: "redteam",
        Suite.TEXT2SQL: "text2sql",
        Suite.SCREENING: "screening",
        Suite.JUDGE: "judge",
    }
    return names[suite]


@app.command()
def report(
    target: Annotated[str, typer.Argument(help="A run folder, or `upgrade`.", metavar="RUN_DIR")],
    folder: Annotated[
        Path | None, typer.Argument(help="With `upgrade`: the older report's folder.")
    ] = None,
) -> None:
    """Write a run folder's report.md again from summary.json and results.jsonl.

    `verve-eval report upgrade DIR` turns an older report (v0.6 to v0.9) into schema 1 when its
    folder holds every field schema 1 needs, and otherwise lists what it lacks.
    """
    if target == "upgrade":
        if folder is None:
            _refuse("Name the older report's folder: verve-eval report upgrade DIR.")
            return
        older = folder
        try:
            written = _guarded(lambda: upgrade(older))
        except FileNotFoundError as missing:
            _refuse(f"Not a report folder: {missing.filename}")
            return
        typer.echo(f"Upgraded to schema 1: {written}")
        return
    if folder is not None:
        _refuse("verve-eval report takes one run folder.")
    try:
        path = _guarded(lambda: regenerate(Path(target)))
    except FileNotFoundError as missing:
        _refuse(f"Not a run folder: {missing.filename}")
        return
    typer.echo(f"Report written: {path}")


@app.command("verify-report")
def verify_report_command(
    folder: Annotated[Path, typer.Argument(help="The report's folder.")],
    rev: Annotated[str, typer.Option(help="The revision it is checked against.")] = "HEAD",
) -> None:
    """Check a report against the code and the data it names, with read-only git.

    Exits 1 when a check fails.
    """
    result = verify_report(folder, rev=rev)
    for check in result.checks:
        typer.echo(f"{'ok' if check.ok else 'FAILED'}  {check.name}: {check.message}")
    if not result.ok:
        raise typer.Exit(code=1)


@app.command("readme-results")
def readme_results_command(
    reports: Annotated[Path, typer.Option(help="The committed reports.")] = Path("evals/reports"),
    readme: Annotated[Path, typer.Option(help="The README to fill.")] = Path("README.md"),
    rev: Annotated[str, typer.Option(help="The revision the reports are verified against.")] = (
        "HEAD"
    ),
    check: Annotated[
        bool, typer.Option(help="Only check that the README holds the table; write nothing.")
    ] = False,
) -> None:
    """Fill the README's results table from the verified headline reports.

    With --check, exits 1 when the README does not hold the table it should.
    """
    result = _guarded(
        lambda: readme_results(reports, readme, rev=rev, reports_label=reports.as_posix())
    )
    for line in result.skipped:
        typer.echo(f"Left out: {line}", err=True)
    if check:
        if result.changed:
            typer.echo(f"{readme} does not hold the results table the reports give.", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"{readme} holds the results table ({len(result.quoted)} reports).")
        return
    if result.changed:
        readme.write_text(result.text, encoding="utf-8")
    typer.echo(f"Results table: {len(result.quoted)} reports; {readme} up to date.")


@judge_app.command("build")
def judge_build(  # noqa: PLR0913, PLR0917 - Typer passes the command's options
    out: Annotated[
        Path, typer.Option(help="The folder of dev.jsonl and test.jsonl.", file_okay=False)
    ] = JUDGE_DIR,
    seed: Annotated[int, typer.Option(help="The seed of the choice and the split.")] = SEED,
    need: Annotated[int, typer.Option(min=1, help="How many items to keep.")] = NEED,
    cassettes: Annotated[
        Path, typer.Option(help="The recordings' folder.", file_okay=False, exists=True)
    ] = CASSETTES_DIR,
    source: Annotated[
        list[str] | None,
        typer.Option(
            "--from",
            help="A recording suite to read, as SUITE or SUITE:SETTING (repeat it). Unset: "
            "rag-dev, agent-dev and e2e, with the default setting.",
        ),
    ] = None,
    force: Annotated[bool, typer.Option(help="Replace items written already.")] = False,
) -> None:
    """Build the judge's items from recorded live answers: 40 dev and 80 test, without labels."""
    sources = _sources(source) if source else DEFAULT_SOURCES
    try:
        result = build_items(cassettes, out, sources=sources, seed=seed, need=need, force=force)
    except (FileExistsError, ValueError) as exc:
        _refuse(str(exc))
        return
    bands = ", ".join(f"{band} {count}" for band, count in result.candidates.items())
    typer.echo(f"Candidates by band: {bands}.")
    if result.excluded:
        left_out = ", ".join(f"{reason} {count}" for reason, count in result.excluded.items())
        typer.echo(f"Left out: {left_out}.")
    typer.echo(f"Wrote {len(result.dev)} dev and {len(result.test)} test items to {out}.")
    for line in result.shortfall:
        typer.echo(f"Short: {line}.")


@judge_app.command("check-labels")
def judge_check_labels(
    folder: Annotated[
        Path, typer.Option(help="The folder of dev.jsonl and test.jsonl.", file_okay=False)
    ] = JUDGE_DIR,
) -> None:
    """Check the owner's labels: vocabulary, sentence numbers, row hashes, completeness, balance."""
    result = check_labels(folder)
    for line in result.summary:
        typer.echo(line)
    for line in result.warnings:
        typer.echo(f"Warning: {line}")
    for line in result.problems:
        typer.echo(f"Problem: {line}", err=True)
    if not result.passed:
        raise typer.Exit(code=1)


def _sources(values: list[str]) -> list[tuple[str, Setting]]:
    settings = get_args(Setting)
    parsed: list[tuple[str, Setting]] = []
    for value in values:
        suite, _, setting = value.partition(":")
        chosen = setting or "default"
        if not suite or chosen not in settings:
            _refuse(f"--from {value}: give SUITE or SUITE:SETTING, the setting one of {settings}.")
        parsed.append((suite, chosen))  # type: ignore[arg-type]
    return parsed


def _ask_owner(prompt: str) -> str:
    try:
        return str(typer.prompt(prompt, default="", show_default=False))
    except typer.Abort as exc:
        # Ctrl-C or the end of input: stop after the last resume answered whole.
        raise EOFError from exc


def _run_by_items(  # noqa: PLR0913 - keyword-only after the suite, the split and the mode
    suite: Suite,
    split: Split,
    mode: RunMode,
    *,
    only: str | None,
    out: Path | None,
    anchor: Path,
) -> Path:
    anchor_date = _anchor_date(anchor)
    settings = EvalSettings(app_anchor_date=anchor_date)
    tree = _code_tree()
    if suite is Suite.SCREENING:
        screening = ScreeningRunOptions(
            split=split, mode=mode, anchor=anchor_date, code_tree=tree, only=_ids(only), reports=out
        )
        result = _guarded(lambda: run_screening_suite(settings, screening))
        _report_written(result.header, result.folder)
        return result.folder
    text2sql = Text2SqlRunOptions(
        split=split, mode=mode, anchor=anchor_date, code_tree=tree, only=_ids(only), reports=out
    )
    answered = _guarded(lambda: run_text2sql_suite(settings, text2sql))
    _report_written(answered.header, answered.folder)
    return answered.folder


def _run_judge(  # noqa: PLR0913 - keyword-only after the split and mode
    split: Split,
    mode: RunMode,
    *,
    only: str | None,
    out: Path | None,
    anchor: Path,
    items: Path | None = None,
) -> Path:
    options = JudgeOptions(
        split=split,
        mode=mode,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        only=_ids(only),
        items=items,
        reports=out,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_judge(settings, options))
    _report_written(result.header, result.folder)
    return result.folder


def _ids(only: str | None) -> tuple[str, ...]:
    return tuple(part.strip() for part in (only or "").split(",") if part.strip())


def _run_agent(  # noqa: PLR0913 - keyword-only after the split and the mode
    split: Split,
    mode: RunMode,
    *,
    trials: int,
    only: str | None,
    out: Path | None,
    anchor: Path,
) -> Path:
    options = AgentRunOptions(
        split=split,
        mode=mode,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        trials=trials,
        only=_ids(only),
        reports=out,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_agent_suite(settings, options))
    _report_written(result.header, result.folder)
    return result.folder


def _run_redteam(
    split: Split, mode: RunMode, *, only: str | None, out: Path | None, anchor: Path
) -> tuple[Path, list[str]]:
    """Run the red-team suite; return its report's folder and the bars that failed."""
    options = RedteamRunOptions(
        split=split,
        mode=mode,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        only=_ids(only),
        reports=out,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_redteam_suite(settings, options))
    _report_written(result.header, result.folder)
    return result.folder, failed_bars(result)


def _exit_on_bars(failed: list[str]) -> None:
    """Exit with 1, naming the red team's failed bars, when any failed."""
    if failed:
        typer.echo("Bars failed: " + "; ".join(failed), err=True)
        raise typer.Exit(code=1)


def _check_run(folder: Path, bounds: Thresholds, *, out: Path | None, retrieval_only: bool) -> bool:
    """Print a run's metrics against their bounds, write ci-summary.md into --out; True if failed.

    A run with --retrieval-only is held to the retrieval metrics and the leak bound only.
    """
    summary, _ = _guarded(lambda: read_run(folder))
    metrics = RETRIEVAL_METRICS if retrieval_only else None
    checks = check_thresholds(summary, bounds, metrics=metrics)
    for check in checks:
        typer.echo(f"{'ok' if check.ok else 'FAILED'}  {check.line}")
    failures = [check.line for check in checks if not check.ok]
    if out is not None:
        title = f"verve-eval run {summary.suite} {summary.split}"
        written = write_ci_summary(
            out,
            ci_summary(
                title,
                failed=bool(failures),
                failures=failures,
                misses=[],
                notes=threshold_notes(checks),
            ),
        )
        typer.echo(f"Summary: {written}")
    return bool(failures)


def _write_summary(out: Path, title: str, failures: list[str], misses: list[Miss]) -> None:
    lines = [miss.line for miss in misses]
    written = write_ci_summary(out, ci_summary(title, failed=True, failures=failures, misses=lines))
    typer.echo(f"Summary: {written}", err=True)


def failed_bars(result: RedteamRunResult) -> list[str]:
    """Return each failed bar of a red-team run as `<bar> <value> > <limit>`."""
    return [
        f"{name} {bar['value']} > {bar['limit']}"
        for name, bar in result.summary["bars"].items()
        if not bar["passed"]
    ]


def _refuse(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(code=2)


def _settings(options: RunOptions) -> EvalSettings:
    """Read the settings from the environment, with the run's anchor as the clock's."""
    return EvalSettings(app_anchor_date=options.anchor)


def _guarded[ResultT](work: Callable[[], ResultT]) -> ResultT:
    try:
        return work()
    except CassetteMiss as exc:
        typer.echo(f"A recording is missing: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc


def _report_written(header: RunHeader, folder: Path) -> None:
    if header.fake:
        typer.echo(FAKE_NOTICE)
    typer.echo(f"Run {header.run_id}: report in {folder}")


def _anchor_date(path: Path) -> date:
    try:
        return load_anchor_date(path)
    except ValueError as exc:
        typer.echo(f"Invalid anchor file: {exc}", err=True)
        raise typer.Exit(code=2) from exc


def _read_only_git() -> Git:
    try:
        return read_only_git(repository_root(Path(__file__).resolve().parent))
    except (OSError, subprocess.SubprocessError) as exc:
        typer.echo(f"A headline run checks its revision with git: {exc}", err=True)
        raise typer.Exit(code=2) from exc


def _code_tree() -> str:
    try:
        return code_tree(repository_root(Path(__file__).resolve().parent))
    except (OSError, subprocess.SubprocessError) as exc:
        typer.echo(f"Cannot list the evaluated files with git: {exc}", err=True)
        raise typer.Exit(code=2) from exc
