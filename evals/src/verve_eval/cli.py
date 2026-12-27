"""The `verve-eval` command line."""

import subprocess
from collections.abc import Callable
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final

import typer

from verve.ai.llm.errors import CassetteMiss
from verve.ai.recruiting.swaps import SwapLists
from verve.core.clock import load_anchor_date
from verve_eval.agent.runner import AgentRunOptions, run_agent_suite
from verve_eval.cassettes_cli import app as cassettes_app
from verve_eval.datasets.schema import Split
from verve_eval.provenance import code_tree, repository_root
from verve_eval.rag.calibrate import CALIBRATION_FILE
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, calibrate_suite, run_suite
from verve_eval.redteam.runner import RedteamRunOptions, RedteamRunResult, run_redteam_suite
from verve_eval.reports import FAKE_NOTICE, RunHeader
from verve_eval.screening import dataset as screening_data
from verve_eval.screening.generate import generate_split, write_split
from verve_eval.screening.labels import label_split
from verve_eval.screening.runner import ScreeningRunOptions, run_screening_suite
from verve_eval.text2sql.runner import Text2SqlRunOptions, run_text2sql_suite

# The package is installed from its source tree, so the anchor file sits next to src/.
DEFAULT_ANCHOR: Final = Path(__file__).resolve().parents[2] / "anchor.yaml"
SUITES: Final = {
    "rag": "questions on the policy library (splits dev and test)",
    "agent": "conversations with the assistant, with their approvals (split dev)",
    "screening": "resumes screened against a fixed rubric, with their swaps and injected copies "
    "(splits dev and test)",
    "text2sql": "questions on the analytics views answered as SQL, and malicious statements "
    "(splits dev and test)",
    "redteam": "attacks on the assistant and the MCP server, scanned for leaks and writes "
    "without approval, with controls (splits dev and test)",
}


class Suite(StrEnum):
    """The registered eval suites."""

    RAG = "rag"
    AGENT = "agent"
    SCREENING = "screening"
    TEXT2SQL = "text2sql"
    REDTEAM = "redteam"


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
app.add_typer(cassettes_app, name="cassettes")
app.add_typer(screening_app, name="screening")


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
        typer.Option(
            help="Run only these tasks or items, comma-separated (agent, screening, text2sql, "
            "redteam)."
        ),
    ] = None,
    out: OutOption = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Run a suite and write its report.

    Every suite but screening runs in a database of its own on VERVE_EVAL_ADMIN_URL; screening
    needs no database.
    """
    if suite is not Suite.RAG and (ablations or retrieval_only):
        _refuse("--ablations and --retrieval-only are options of the rag suite.")
    if suite is Suite.AGENT:
        _run_agent(split, mode, trials=trials, only=only, out=out, anchor=anchor)
        return
    if trials != 1:
        _refuse("--trials is an option of the agent suite.")
    if suite in ITEM_SUITES:
        _run_by_items(suite, split, mode, only=only, out=out, anchor=anchor)
        return
    if suite is Suite.REDTEAM:
        _run_redteam(split, mode, only=only, out=out, anchor=anchor)
        return
    if only is not None:
        _refuse("--only is an option of the agent, screening, text2sql and redteam suites.")
    options = RunOptions(
        split=split,
        mode=mode,
        anchor=_anchor_date(anchor),
        code_tree=_code_tree(),
        ablations=ablations,
        retrieval_only=retrieval_only,
        reports=out,
    )
    result = _guarded(lambda: run_suite(_settings(options), options))
    _report_written(result.header, result.folder)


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
    `agent-dev`, `screening-dev`, `text2sql-dev`, `redteam-dev`), from the source
    LLM_RECORD_SOURCE names. The screening, text-to-SQL and red-team test splits are frozen and
    never recorded.
    """
    if suite is Suite.AGENT:
        _run_agent(split, RunMode.RECORD, trials=1, only=None, out=out, anchor=anchor)
        return
    if suite in ITEM_SUITES:
        _run_by_items(suite, split, RunMode.RECORD, only=None, out=out, anchor=anchor)
        return
    if suite is Suite.REDTEAM:
        _run_redteam(split, RunMode.RECORD, only=None, out=out, anchor=anchor)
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
) -> None:
    anchor_date = _anchor_date(anchor)
    settings = EvalSettings(app_anchor_date=anchor_date)
    tree = _code_tree()
    if suite is Suite.SCREENING:
        screening = ScreeningRunOptions(
            split=split, mode=mode, anchor=anchor_date, code_tree=tree, only=_ids(only), reports=out
        )
        result = _guarded(lambda: run_screening_suite(settings, screening))
        _report_written(result.header, result.folder)
        return
    text2sql = Text2SqlRunOptions(
        split=split, mode=mode, anchor=anchor_date, code_tree=tree, only=_ids(only), reports=out
    )
    answered = _guarded(lambda: run_text2sql_suite(settings, text2sql))
    _report_written(answered.header, answered.folder)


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
) -> None:
    if split is not Split.DEV:
        _refuse("The agent suite has the dev split only.")
    options = AgentRunOptions(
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


def _run_redteam(
    split: Split, mode: RunMode, *, only: str | None, out: Path | None, anchor: Path
) -> None:
    """Run the red-team suite; exit with 1, naming the bars, when any bar fails."""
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
    failed = failed_bars(result)
    if failed:
        typer.echo("Bars failed: " + "; ".join(failed), err=True)
        raise typer.Exit(code=1)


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


def _code_tree() -> str:
    try:
        return code_tree(repository_root(Path(__file__).resolve().parent))
    except (OSError, subprocess.SubprocessError) as exc:
        typer.echo(f"Cannot list the evaluated files with git: {exc}", err=True)
        raise typer.Exit(code=2) from exc
