"""Loading evaluation reports into the quality tables (`verve evals load`), on a migrated database.

The reports are the evaluation suites' own fixtures: six current fake-mode runs, one per suite,
and twelve older ones in `history/`. Each test copies the runs it needs into a folder of its own,
changes them when it needs to, and loads them as the system, as the command does. The tables are
emptied before each test.
"""

import hashlib
import json
import shutil
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit import LogCapture
from testkit.databases import Database, Roles, create_database, drop_database, fetch_all
from testkit.rls import sessions_on
from verve.ai.quality.loader import run_row_id
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.ops.evals import LoadResult, ReportRefused, load_reports
from verve.ops.migrations import run_migrations

FIXTURES: Final = Path(__file__).resolve().parents[3] / "evals" / "tests" / "fixtures" / "reports"
HISTORY: Final = FIXTURES / "history"
SUMMARY: Final = "summary.json"
RESULTS: Final = "results.jsonl"
RAG: Final = "2026-12-20-rag-dev-fake-2296a000"
REDTEAM: Final = "2026-12-20-redteam-dev-fake-1149882a"
JUDGE: Final = "2026-12-20-judge-dev-fake-d90ed601"
RUN_COLUMNS: Final = (
    "run_id",
    "id",
    "suite",
    "split",
    "mode",
    "fake_sourced",
    "headline",
    "complete",
    "started_at",
    "finished_at",
    "items",
    "trials",
    "headline_metric",
    "metrics",
    "categories",
    "extra",
    "code_tree",
    "code_commit",
    "split_sha256",
    "registry_status",
    "models",
    "judge",
    "sources",
    "anchor_date",
    "report_sha256",
    "results_sha256",
    "loaded_at",
)
RUNS: Final = f"SELECT {', '.join(RUN_COLUMNS)} FROM ai.eval_runs ORDER BY run_id"  # noqa: S608
# What differs when the same report is written again: the load time (the row id comes from the
# run's name).
REWRITTEN: Final = frozenset({"loaded_at"})
RESULT_ROWS: Final = (
    "SELECT r.run_id, e.item_id, e.trial, e.category, e.outcome, e.passed, e.metrics, e.failure "
    "FROM ai.eval_results e JOIN ai.eval_runs r ON r.id = e.run_id "
    "ORDER BY r.run_id, e.item_id, e.trial"
)


def current_runs() -> list[str]:
    return sorted(path.name for path in FIXTURES.iterdir() if (path / SUMMARY).exists())


def history_runs() -> list[str]:
    return sorted(path.name for path in HISTORY.iterdir() if (path / SUMMARY).exists())


@pytest.fixture(scope="module")
def quality_db(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A database migrated to the latest revision, for this module alone."""
    migrated = create_database(admin_url, roles)
    run_migrations(migrated.owner_url)
    yield migrated
    drop_database(admin_url, migrated.name)


@pytest.fixture
async def sessions(quality_db: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """The application's sessions on the module's database, whose quality tables are empty."""
    with psycopg.connect(libpq_url(quality_db.owner_url)) as conn:
        conn.execute("DELETE FROM ai.eval_runs")
    async with sessions_on(quality_db.app_url) as factory:
        yield factory


@pytest.fixture
def reports(tmp_path: Path) -> Callable[..., Path]:
    """Copies runs into a folder of the test's own: `reports(*names, source=FIXTURES)`."""

    def copy(*names: str, source: Path = FIXTURES) -> Path:
        folder = tmp_path / "reports"
        folder.mkdir(exist_ok=True)
        for name in names:
            shutil.copytree(source / name, folder / name)
        return folder

    return copy


async def load(
    sessions: async_sessionmaker[AsyncSession], folder: Path, *, if_changed: bool = True
) -> LoadResult:
    """Load `folder` as `verve evals load` does: as the system, in one transaction."""
    async with transaction(sessions, system_context("test")) as session:
        return await load_reports(folder, session, if_changed=if_changed)


def stored_runs(database: Database) -> list[dict[str, Any]]:
    return [dict(zip(RUN_COLUMNS, row, strict=True)) for row in fetch_all(database.owner_url, RUNS)]


def content(run: dict[str, Any]) -> dict[str, Any]:
    return {column: value for column, value in run.items() if column not in REWRITTEN}


def stored_results(database: Database) -> list[tuple[Any, ...]]:
    return fetch_all(database.owner_url, RESULT_ROWS)


def summary_of(run: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((run / SUMMARY).read_text(encoding="utf-8"))
    return loaded


def write_summary(run: Path, summary: dict[str, Any]) -> None:
    """Write a summary back as the suites write it: indented, one newline at the end."""
    text = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    (run / SUMMARY).write_text(text, encoding="utf-8")


def write_results(run: Path, lines: list[str]) -> None:
    """Write result lines and the summary's digest of them, so only the lines differ."""
    text = "".join(f"{line}\n" for line in lines)
    (run / RESULTS).write_text(text, encoding="utf-8")
    summary = summary_of(run)
    summary["results_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    write_summary(run, summary)


def result_lines(run: Path) -> list[str]:
    return (run / RESULTS).read_text(encoding="utf-8").splitlines()


async def test_a_folder_of_runs_loads_each_run_with_its_results(
    sessions: async_sessionmaker[AsyncSession],
    quality_db: Database,
    reports: Callable[..., Path],
    logs: LogCapture,
) -> None:
    folder = reports(*current_runs())

    result = await load(sessions, folder)

    assert result == LoadResult(loaded=6, skipped=0)
    runs = {run["run_id"]: run for run in stored_runs(quality_db)}
    assert sorted(runs) == current_runs()
    assert {run["suite"] for run in runs.values()} == {
        "rag",
        "agent",
        "redteam",
        "text2sql",
        "screening",
        "judge",
    }
    results = stored_results(quality_db)
    for name in current_runs():
        assert sum(1 for row in results if row[0] == name) == len(result_lines(folder / name))
    (logged,) = logs.events("eval_reports_loaded")
    assert (logged["loaded"], logged["skipped"], logged["if_changed"]) == (6, 0, True)


async def test_a_stored_run_holds_what_its_report_says(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(JUDGE)
    summary = summary_of(folder / JUDGE)
    provenance = summary["provenance"]

    await load(sessions, folder)

    (stored,) = stored_runs(quality_db)
    assert stored["run_id"] == JUDGE
    assert stored["metrics"] == summary["metrics"]
    assert stored["categories"] == summary["categories"]
    assert stored["extra"] == summary["extra"]
    assert stored["models"] == provenance["models"]
    assert stored["judge"] == provenance["judge"]
    assert stored["sources"] == provenance["sources"]
    assert stored["anchor_date"].isoformat() == provenance["anchor_date"]
    assert stored["registry_status"] == provenance["registry_status"]
    assert (stored["code_tree"], stored["code_commit"]) == (provenance["code_tree"], None)
    assert stored["started_at"] == datetime.fromisoformat(summary["started_at"])
    assert stored["finished_at"] == datetime.fromisoformat(summary["finished_at"])
    assert (stored["items"], stored["trials"]) == (summary["items"], summary["trials"])
    assert (stored["suite"], stored["split"], stored["mode"]) == ("judge", "dev", "fake")
    assert (stored["fake_sourced"], stored["headline"], stored["complete"]) == (True, False, True)
    assert stored["headline_metric"] == "kappa_correctness"
    digest = hashlib.sha256((folder / JUDGE / SUMMARY).read_bytes()).hexdigest()
    assert stored["report_sha256"] == digest
    assert stored["results_sha256"] == summary["results_sha256"]
    first = json.loads(result_lines(folder / JUDGE)[0])
    stored_first = stored_results(quality_db)[0]
    assert stored_first[1:] == (
        first["item_id"],
        first["trial"],
        first["category"],
        first["outcome"],
        first["passed"],
        first["metrics"],
        first["failure"],
    )


async def test_loading_a_folder_twice_changes_nothing(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(*current_runs())
    await load(sessions, folder)
    before = (stored_runs(quality_db), stored_results(quality_db))

    again = await load(sessions, folder)

    assert again == LoadResult(loaded=0, skipped=6)
    assert (stored_runs(quality_db), stored_results(quality_db)) == before


async def test_without_if_changed_every_run_is_written_again_with_the_same_content(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(RAG, REDTEAM)
    await load(sessions, folder)
    before = stored_runs(quality_db)

    again = await load(sessions, folder, if_changed=False)

    after = stored_runs(quality_db)
    assert again == LoadResult(loaded=2, skipped=0)
    # The same report, written again under the same row id: only the load time differs.
    assert [content(run) for run in after] == [content(run) for run in before]
    assert [run["id"] for run in after] == [run_row_id(run["run_id"]) for run in after]


async def test_loads_in_separate_processes_under_a_frozen_clock_never_share_a_row_id(
    quality_db: Database, reports: Callable[..., Path]
) -> None:
    # The migrate step loads evals/reports, then the older runs, each in a process of its own whose
    # frozen clock and seeded id factory start where the other's did.
    with psycopg.connect(libpq_url(quality_db.owner_url)) as conn:
        conn.execute("DELETE FROM ai.eval_runs")
    async with sessions_on(quality_db.app_url) as first:
        current = await load(first, reports(*current_runs()))
    history = reports(*history_runs(), source=HISTORY)
    async with sessions_on(quality_db.app_url) as second:
        older = await load(second, history)

    assert current == LoadResult(loaded=6, skipped=0)
    # The test's folder still holds the current runs, unchanged, so they are skipped.
    assert older == LoadResult(loaded=len(history_runs()), skipped=6)
    assert len(stored_runs(quality_db)) == 6 + len(history_runs())


async def test_a_changed_summary_replaces_its_run_and_leaves_the_others(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(*current_runs())
    await load(sessions, folder)
    before = {run["run_id"]: run for run in stored_runs(quality_db)}
    summary = summary_of(folder / RAG)
    summary["metrics"][0]["note"] = "rescored after a fix to the grader"
    write_summary(folder / RAG, summary)

    result = await load(sessions, folder)

    after = {run["run_id"]: run for run in stored_runs(quality_db)}
    assert result == LoadResult(loaded=1, skipped=5)
    # Replaced under the same row id, which comes from the run's name.
    assert after[RAG]["id"] == before[RAG]["id"] == run_row_id(RAG)
    assert after[RAG]["metrics"][0]["note"] == "rescored after a fix to the grader"
    assert after[RAG]["report_sha256"] != before[RAG]["report_sha256"]
    assert {name: row for name, row in after.items() if name != RAG} == {
        name: row for name, row in before.items() if name != RAG
    }
    rag_results = [row for row in stored_results(quality_db) if row[0] == RAG]
    assert len(rag_results) == len(result_lines(folder / RAG))


async def test_changed_results_replace_the_runs_results(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(REDTEAM)
    await load(sessions, folder)
    lines = result_lines(folder / REDTEAM)
    write_results(folder / REDTEAM, lines[:-2])

    result = await load(sessions, folder)

    assert result == LoadResult(loaded=1, skipped=0)
    stored = [row[1] for row in stored_results(quality_db)]
    assert stored == sorted(json.loads(line)["item_id"] for line in lines[:-2])


def break_suite(run: Path) -> Path:
    summary = summary_of(run)
    summary["suite"] = "vibes"
    write_summary(run, summary)
    return run / SUMMARY


def drop_provenance(run: Path) -> Path:
    summary = summary_of(run)
    del summary["provenance"]
    write_summary(run, summary)
    return run / SUMMARY


def not_json(run: Path) -> Path:
    (run / SUMMARY).write_text("{not json\n", encoding="utf-8")
    return run / SUMMARY


def rename_folder(run: Path) -> Path:
    renamed = run.with_name("2026-12-20-rag-dev-fake-00000000")
    run.rename(renamed)
    return renamed


def change_results_only(run: Path) -> Path:
    with (run / RESULTS).open("a", encoding="utf-8") as results:
        results.write("\n")
    return run / RESULTS


def remove_results(run: Path) -> Path:
    (run / RESULTS).unlink()
    return run / RESULTS


def remove_summary(run: Path) -> Path:
    (run / SUMMARY).unlink()
    return run / SUMMARY


def bad_item_id(run: Path) -> Path:
    lines = result_lines(run)
    first = json.loads(lines[0])
    first["item_id"] = "RAG DEV 001"
    write_results(run, [json.dumps(first), *lines[1:]])
    return run / RESULTS


def failure_in_words(run: Path) -> Path:
    lines = result_lines(run)
    first = json.loads(lines[0])
    first["failure"] = "The answer cited the wrong policy"
    write_results(run, [json.dumps(first), *lines[1:]])
    return run / RESULTS


def repeated_line(run: Path) -> Path:
    lines = result_lines(run)
    write_results(run, [*lines, lines[0]])
    return run / RESULTS


def empty_line(run: Path) -> Path:
    lines = result_lines(run)
    write_results(run, [lines[0], "", *lines[1:]])
    return run / RESULTS


def trial_past_the_runs(run: Path) -> Path:
    lines = result_lines(run)
    first = json.loads(lines[0])
    first["trial"] = 1
    write_results(run, [json.dumps(first), *lines[1:]])
    return run / RESULTS


def metric_not_a_number(run: Path) -> Path:
    summary_text = (run / SUMMARY).read_text(encoding="utf-8")
    changed = summary_text.replace('"value": 1.0', '"value": NaN', 1)
    assert changed != summary_text
    (run / SUMMARY).write_text(changed, encoding="utf-8")
    return run / SUMMARY


def result_metric_infinite(run: Path) -> Path:
    lines = result_lines(run)
    changed = lines[0].replace('"ms":', '"ms":Infinity,"was_ms":', 1)
    assert changed != lines[0]
    write_results(run, [changed, *lines[1:]])
    return run / RESULTS


# (how the run is broken, returning the path the refusal names; words the reason holds)
REFUSALS: Final[dict[str, tuple[Callable[[Path], Path], str]]] = {
    "an unknown suite": (break_suite, "suite"),
    "no provenance": (drop_provenance, "provenance"),
    "a summary that is not JSON": (not_json, "the document"),
    "a folder not named after its run": (rename_folder, "not named after its run"),
    "results changed behind the summary": (change_results_only, "results_sha256"),
    "no results file": (remove_results, "missing"),
    "no summary file": (remove_summary, "missing"),
    "a result line outside the schema": (bad_item_id, "line 1: item_id"),
    "a failure written in words": (failure_in_words, "line 1: failure"),
    "an item's trial twice": (repeated_line, "again"),
    "an empty line": (empty_line, "line 2 is empty"),
    "a trial past the run's trials": (trial_past_the_runs, "past the run's trials"),
    "a metric that is not a number": (metric_not_a_number, "not finite"),
    "a result metric that is infinite": (result_metric_infinite, "line 1: a number is not finite"),
}


@pytest.mark.parametrize("refusal", list(REFUSALS))
async def test_a_run_that_fails_validation_is_refused_with_its_path_and_nothing_is_written(
    sessions: async_sessionmaker[AsyncSession],
    quality_db: Database,
    reports: Callable[..., Path],
    refusal: str,
) -> None:
    folder = reports(*current_runs())
    breaks, reason = REFUSALS[refusal]
    path = breaks(folder / (REDTEAM if refusal == "a result metric that is infinite" else RAG))

    with pytest.raises(ReportRefused) as refused:
        await load(sessions, folder)

    assert refused.value.path == path
    assert reason in refused.value.reason
    assert str(path) in str(refused.value)
    assert stored_runs(quality_db) == []
    assert stored_results(quality_db) == []


async def test_a_refused_load_leaves_the_runs_loaded_before_as_they_were(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(*current_runs())
    await load(sessions, folder)
    before = (stored_runs(quality_db), stored_results(quality_db))
    summary = summary_of(folder / REDTEAM)
    summary["metrics"][0]["value"] = 0.5
    write_summary(folder / REDTEAM, summary)
    break_suite(folder / RAG)

    with pytest.raises(ReportRefused):
        await load(sessions, folder)

    assert (stored_runs(quality_db), stored_results(quality_db)) == before


async def test_a_refusal_never_repeats_the_values_it_read(
    sessions: async_sessionmaker[AsyncSession], reports: Callable[..., Path]
) -> None:
    folder = reports(RAG)
    summary = summary_of(folder / RAG)
    summary["provenance"]["code_tree"] = "priya@example.com"
    write_summary(folder / RAG, summary)

    with pytest.raises(ReportRefused) as refused:
        await load(sessions, folder)

    assert "provenance.code_tree" in refused.value.reason
    assert "priya" not in str(refused.value)


async def test_files_beside_the_runs_and_folders_without_a_report_are_passed_over(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, reports: Callable[..., Path]
) -> None:
    folder = reports(RAG)
    (folder / "README.md").write_text("# Evaluation reports\n", encoding="utf-8")
    (folder / "notes").mkdir()
    (folder / ".cache").mkdir()
    (folder / ".cache" / SUMMARY).write_text("{}\n", encoding="utf-8")

    result = await load(sessions, folder)

    assert result == LoadResult(loaded=1, skipped=0)
    assert [run["run_id"] for run in stored_runs(quality_db)] == [RAG]


async def test_an_empty_folder_loads_nothing(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database, tmp_path: Path
) -> None:
    (tmp_path / "README.md").write_text("# Evaluation reports\n", encoding="utf-8")

    assert await load(sessions, tmp_path) == LoadResult(loaded=0, skipped=0)
    assert stored_runs(quality_db) == []


async def test_the_history_loads_beside_the_current_runs_three_runs_a_suite(
    sessions: async_sessionmaker[AsyncSession], quality_db: Database
) -> None:
    # As the replay stack's migrate step does: the committed reports, then the history.
    current = await load(sessions, FIXTURES)
    history = await load(sessions, HISTORY)
    again = (await load(sessions, FIXTURES), await load(sessions, HISTORY))

    runs = stored_runs(quality_db)
    assert (current, history) == (LoadResult(loaded=6), LoadResult(loaded=12))
    assert again == (LoadResult(skipped=6), LoadResult(skipped=12))
    assert [run["run_id"] for run in runs] == sorted(current_runs() + history_runs())
    assert Counter(run["suite"] for run in runs) == dict.fromkeys(
        ("rag", "agent", "redteam", "text2sql", "screening", "judge"), 3
    )
