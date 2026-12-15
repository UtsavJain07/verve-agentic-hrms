"""The `verve-eval` command line."""

import subprocess
from collections.abc import Callable
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final

import typer

from verve.ai.llm.errors import CassetteMiss
from verve.core.clock import load_anchor_date
from verve_eval.agent.runner import AgentRunOptions, run_agent_suite
from verve_eval.cassettes_cli import app as cassettes_app
from verve_eval.datasets.schema import Split
from verve_eval.provenance import code_tree, repository_root
from verve_eval.rag.calibrate import CALIBRATION_FILE
from verve_eval.rag.runner import EvalSettings, RunMode, RunOptions, calibrate_suite, run_suite
from verve_eval.reports import FAKE_NOTICE, RunHeader

# The package is installed from its source tree, so the anchor file sits next to src/.
DEFAULT_ANCHOR: Final = Path(__file__).resolve().parents[2] / "anchor.yaml"
SUITES: Final = {
    "rag": "questions on the policy library (splits dev and test)",
    "agent": "conversations with the assistant, with their approvals (split dev)",
}


class Suite(StrEnum):
    """The registered eval suites."""

    RAG = "rag"
    AGENT = "agent"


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
app.add_typer(cassettes_app, name="cassettes")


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
        str | None, typer.Option(help="Run only these tasks, comma-separated (agent only).")
    ] = None,
    out: OutOption = None,
    anchor: AnchorOption = DEFAULT_ANCHOR,
) -> None:
    """Run a suite in a database of its own on VERVE_EVAL_ADMIN_URL, and write its report."""
    if suite is Suite.AGENT:
        if ablations or retrieval_only:
            _refuse("--ablations and --retrieval-only are options of the rag suite.")
        _run_agent(split, mode, trials=trials, only=only, out=out, anchor=anchor)
        return
    if trials != 1 or only is not None:
        _refuse("--trials and --only are options of the agent suite.")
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

    The same as `run --mode record --ablations` (the agent suite: `run --mode record`): what is
    recorded already is replayed, the rest is recorded into the split's suite (`rag-dev`,
    `agent-dev`), from the source LLM_RECORD_SOURCE names.
    """
    if suite is Suite.AGENT:
        _run_agent(split, RunMode.RECORD, trials=1, only=None, out=out, anchor=anchor)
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
        only=tuple(part.strip() for part in (only or "").split(",") if part.strip()),
        reports=out,
    )
    settings = EvalSettings(app_anchor_date=options.anchor)
    result = _guarded(lambda: run_agent_suite(settings, options))
    _report_written(result.header, result.folder)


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
