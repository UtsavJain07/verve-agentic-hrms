"""Reading evaluation reports from their folders, and writing them into the quality tables.

A report folder holds one folder per run, named after the run, with its `summary.json` and its
`results.jsonl` (and `report.md`, which is not read). Other files beside the run folders, such as
a README, are not runs and are passed over, as is a folder holding neither report file.

`read_reports` validates every run before anything is written: each summary against schema 1,
the folder's name against the run's id, the results' digest against the summary, and every
result line against schema 1, once per item and trial. The first run that fails is refused with
its path and the reason (`ReportRefused`), and the caller writes nothing. `store_report` then
replaces one run in the caller's transaction: it deletes the stored run (its results go with it)
and inserts the run and its results again.
"""

import hashlib
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.quality.models import EvalResultRow, EvalRunRow
from verve.ai.quality.reports import ReportSummary, ResultRow

SUMMARY_FILE: Final = "summary.json"
RESULTS_FILE: Final = "results.jsonl"
# The largest count an `integer` column holds.
MAX_ITEMS: Final = 2**31 - 1
# A run's row id comes from its name, not from the session's id factory: a reload keeps it, and
# loads in separate processes never meet. Under a frozen clock every process's factory replays the
# same ids, so the migrate step's second load (the older runs, after evals/reports) drew ids the
# first had used.
NAMESPACE_EVAL_RUN: Final = uuid.uuid5(uuid.NAMESPACE_URL, "urn:verve:eval-run")


class ReportRefused(Exception):
    """A run folder failed validation, so nothing of the load is written.

    Args:
        path: The run folder, or the file in it, that failed.
        reason: What is wrong with it, without the values it holds.
    """

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RunReport:
    """One run's report, read and validated.

    Attributes:
        folder: The run's folder.
        summary: Its `summary.json`.
        results: Its `results.jsonl`, line by line.
        report_sha256: The digest of `summary.json` as stored, which tells a changed report.
    """

    folder: Path
    summary: ReportSummary
    results: tuple[ResultRow, ...]
    report_sha256: str


def read_reports(folder: Path) -> list[RunReport]:
    """Read and validate every run under `folder`, in the order of their names.

    Args:
        folder: A folder of run folders.

    Returns:
        The runs, each validated.

    Raises:
        ReportRefused: If any run fails validation: the caller must write none of them.
    """
    return [read_run(path) for path in run_folders(folder)]


def run_folders(folder: Path) -> list[Path]:
    """Return the run folders under `folder`: the folders holding either report file."""
    return sorted(
        path
        for path in folder.iterdir()
        if path.is_dir()
        and not path.name.startswith(".")
        and ((path / SUMMARY_FILE).exists() or (path / RESULTS_FILE).exists())
    )


def read_run(folder: Path) -> RunReport:
    """Read and validate one run folder.

    Raises:
        ReportRefused: If a file is missing or unreadable, or breaks schema 1 or the rules above.
    """
    raw = _read(folder / SUMMARY_FILE)
    try:
        summary = ReportSummary.model_validate_json(raw)
    except ValidationError as error:
        raise ReportRefused(folder / SUMMARY_FILE, _first_error(error)) from error
    if folder.name != summary.run_id:
        raise ReportRefused(folder, f"the folder is not named after its run, {summary.run_id}")
    if summary.items > MAX_ITEMS:
        raise ReportRefused(folder / SUMMARY_FILE, "items is too large")
    _check_storable(folder / SUMMARY_FILE, summary.model_dump(mode="json"))
    results = _read(folder / RESULTS_FILE)
    if hashlib.sha256(results).hexdigest() != summary.results_sha256:
        raise ReportRefused(
            folder / RESULTS_FILE, "its SHA-256 is not the summary's results_sha256"
        )
    rows = _result_rows(folder / RESULTS_FILE, results, summary.trials)
    return RunReport(folder, summary, rows, hashlib.sha256(raw).hexdigest())


def run_row_id(run_id: str) -> uuid.UUID:
    """Return the row id of the run named `run_id`: the same on every load, in every process."""
    return uuid.uuid5(NAMESPACE_EVAL_RUN, run_id)


async def stored_digest(session: AsyncSession, run_id: str) -> str | None:
    """Return the digest of the stored report of `run_id`, or `None` when it is not loaded."""
    digest: str | None = await session.scalar(
        select(EvalRunRow.report_sha256).where(EvalRunRow.run_id == run_id)
    )
    return digest


async def store_report(session: AsyncSession, report: RunReport, *, loaded_at: datetime) -> None:
    """Replace the run of `report` in the quality tables, in the session's transaction.

    Args:
        session: A session acting as the system.
        report: The validated report.
        loaded_at: When the load happened, from the Clock.
    """
    summary = report.summary
    await session.execute(
        delete(EvalRunRow).where(EvalRunRow.run_id == summary.run_id),
        execution_options={"synchronize_session": False},
    )
    row_id = run_row_id(summary.run_id)
    await session.execute(
        insert(EvalRunRow).values(_run_values(report, loaded_at) | {"id": row_id})
    )
    if report.results:
        await session.execute(
            insert(EvalResultRow), [_result_values(row_id, row) for row in report.results]
        )


def _run_values(report: RunReport, loaded_at: datetime) -> dict[str, Any]:
    summary = report.summary
    provenance = summary.provenance
    stored = summary.model_dump(mode="json")
    return {
        "run_id": summary.run_id,
        "suite": summary.suite,
        "split": summary.split,
        "mode": summary.mode,
        "fake_sourced": summary.fake_sourced,
        "headline": summary.headline,
        "complete": summary.complete,
        "started_at": summary.started_at,
        "finished_at": summary.finished_at,
        "items": summary.items,
        "trials": summary.trials,
        "headline_metric": summary.headline_metric,
        "metrics": stored["metrics"],
        "categories": stored["categories"],
        "extra": stored["extra"],
        "code_tree": provenance.code_tree,
        "code_commit": provenance.code_commit,
        "split_sha256": provenance.split_sha256,
        "registry_status": provenance.registry_status,
        "models": stored["provenance"]["models"],
        "judge": stored["provenance"]["judge"],
        "sources": list(provenance.sources),
        "anchor_date": provenance.anchor_date,
        "report_sha256": report.report_sha256,
        "results_sha256": summary.results_sha256,
        "loaded_at": loaded_at,
    }


def _result_values(run_row_id: uuid.UUID, row: ResultRow) -> dict[str, Any]:
    return {
        "run_id": run_row_id,
        "item_id": row.item_id,
        "trial": row.trial,
        "category": row.category,
        "outcome": row.outcome,
        "passed": row.passed,
        "metrics": row.metrics,
        "failure": row.failure,
    }


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as error:
        raise ReportRefused(path, "the file is missing") from error
    except OSError as error:
        raise ReportRefused(path, "the file cannot be read") from error


def _result_rows(path: Path, raw: bytes, trials: int) -> tuple[ResultRow, ...]:
    """Return the result lines, each validated, each item's trial once and within the run."""
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ReportRefused(path, "the file is not UTF-8 text") from error
    rows: list[ResultRow] = []
    seen: set[tuple[str, int]] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            raise ReportRefused(path, f"line {number} is empty")
        try:
            row = ResultRow.model_validate_json(line)
        except ValidationError as error:
            raise ReportRefused(path, f"line {number}: {_first_error(error)}") from error
        if row.trial >= trials:
            raise ReportRefused(path, f"line {number}: trial {row.trial} is past the run's trials")
        if (row.item_id, row.trial) in seen:
            raise ReportRefused(path, f"line {number}: {row.item_id} trial {row.trial} again")
        seen.add((row.item_id, row.trial))
        _check_storable(path, row.model_dump(mode="json"), line=number)
        rows.append(row)
    return tuple(rows)


def _check_storable(path: Path, value: object, *, line: int | None = None) -> None:
    """Refuse what the database cannot store: a number that is not finite, or a NUL character.

    Schema 1 lets both through (Python's JSON reads `NaN`), but `jsonb` and `text` hold neither.
    """
    where = "" if line is None else f"line {line}: "
    problem = _unstorable(value)
    if problem is not None:
        raise ReportRefused(path, f"{where}{problem}")


def _unstorable(value: object) -> str | None:
    """Return what in `value` the database cannot store, looking through lists and objects."""
    if isinstance(value, float) and not math.isfinite(value):
        return "a number is not finite"
    if isinstance(value, str) and "\x00" in value:
        return "a text holds a NUL character"
    if isinstance(value, dict):
        return _first_unstorable([*value.keys(), *value.values()])
    if isinstance(value, list | tuple):
        return _first_unstorable(value)
    return None


def _first_unstorable(values: Sequence[object]) -> str | None:
    return next((problem for item in values if (problem := _unstorable(item)) is not None), None)


def _first_error(error: ValidationError) -> str:
    """The first problem of a validation error, by its place and message, never its value."""
    problems: Sequence[Any] = error.errors(include_url=False, include_input=False)
    first = problems[0]
    place = ".".join(str(part) for part in first["loc"]) or "the document"
    more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
    return f"{place}: {first['msg']}{more}"
