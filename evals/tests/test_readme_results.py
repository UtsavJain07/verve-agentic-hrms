"""`verve-eval readme-results`: the README's table, from verified headline reports only."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.quality.reports import JudgeUse, ResultRow
from verve.core.config import AppProfile
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.judge.prompt import PROMPT_FILE, prompt_sha256
from verve_eval.judge.report import JudgeStanding
from verve_eval.judge.runner import JudgeOptions, run_judge
from verve_eval.live.guard import listing_tree
from verve_eval.rag.metrics import rag_metrics
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.readme import (
    END,
    NO_CALIBRATION,
    NO_RESULTS,
    START,
    Headline,
    readme_results,
    replace_block,
    results_block,
)
from verve_eval.reports import RunHeader, RunRecord, read_run, write_run
from verve_eval.text2sql.dataset import DATASETS_DIR as TEXT2SQL_DIR
from verve_eval.text2sql.dataset import load_split as text2sql_split
from verve_eval.text2sql.metrics import (
    QuestionResult,
    question_row,
    text2sql_categories,
    text2sql_metrics,
)
from verve_eval.verify import MODELS_PATH, REGISTRY_PATH

HEAD: Final = "2" * 40
STRONG: Final = "openai/gpt-oss-120b"
ANCHOR: Final = date(2026, 10, 26)
ROOT: Final = Path(__file__).resolve().parents[2]
FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"
LISTING: Final = f"100644 blob {'a' * 40}\tbackend/src/app.py\0".encode()
TREE: Final = listing_tree(LISTING)
README: Final = f"# Verve\n\nIntro.\n\n## Results\n\n{START}\nold table\n{END}\n\n## More\n"


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class Lister:
    """One commit, HEAD, whose tree the reports were made on."""

    def tree(self, rev: str) -> bytes:
        assert rev == HEAD
        return LISTING

    def commit(self, rev: str) -> str | None:
        return HEAD if rev in {"HEAD", HEAD} else None

    def history(self, rev: str, limit: int) -> list[str]:
        del rev, limit
        return [HEAD]

    def is_ancestor(self, commit: str, rev: str) -> bool:
        del rev
        return commit == HEAD


def reader(status: str = "frozen") -> dict[tuple[str, str], bytes]:
    sha = text2sql_split(Split.TEST).sha256
    registry = (
        "| Suite | Split | Dataset version | SHA-256 | Status |\n| --- | --- | --- | --- | --- |\n"
        f"| text2sql | test | 1 | `{sha}` | {status} |\n"
    )
    return {
        (HEAD, "evals/datasets/text2sql/test.jsonl"): (TEXT2SQL_DIR / "test.jsonl").read_bytes(),
        (HEAD, MODELS_PATH): (ROOT / MODELS_PATH).read_bytes(),
        ("HEAD", REGISTRY_PATH): registry.encode(),
    }


class Reader:
    """The files the checks read."""

    def __init__(self, files: dict[tuple[str, str], bytes]) -> None:
        self.files = files

    def __call__(self, rev: str, path: str) -> bytes | None:
        return self.files.get((rev, path))


def text2sql_run(
    root: Path, *, day: int = 24, headline: bool = True, complete: bool = True, correct: int = 3
) -> Path:
    rows = [
        question_row(
            QuestionResult(
                item_id=f"text2sql-test-{number:03d}",
                persona="meera",
                tags=(),
                status="answered",
                attempts=1,
                sql="SELECT 1",
                valid_sql=True,
                rejection=None,
                verdict="correct" if number <= correct else "wrong_rows",
                gold_error=None,
                latency_ms=100,
                rows=1,
                gold_rows=1,
                chart=None,
            ),
            [STRONG],
        )
        for number in range(1, 5)
    ]
    started = datetime(2026, 12, day, 9, tzinfo=UTC)
    header = RunHeader(
        suite="text2sql",
        split="test",
        dataset_version=1,
        split_sha256=text2sql_split(Split.TEST).sha256,
        items={"questions": 4},
        mode="live",
        day=started.date(),
        code_tree=TREE,
        anchor=ANCHOR,
        sources={"live": 4},
        models=[{"tier": "strong", "model": STRONG, "calls": 4}],
    )
    record = RunRecord(
        header=header,
        started_at=started,
        finished_at=started + timedelta(hours=1),
        metrics=text2sql_metrics(rows),
        rows=rows,
        categories=text2sql_categories(rows),
        complete=complete,
        code_commit=HEAD,
        headline=headline,
        pins={"strong": STRONG} if headline else {},
    )
    return write_run(record, root=root)


def test_with_no_headline_report_the_block_says_results_arrive_later(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")
    text2sql_run(tmp_path / "reports", headline=False)

    result = readme_results(
        tmp_path / "reports", readme, rev="HEAD", lister=Lister(), reader=Reader(reader())
    )

    assert result.changed
    assert result.quoted == []
    assert result.text == README.replace("old table", NO_RESULTS)


def test_the_latest_verified_headline_report_of_a_suite_gives_its_row(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    text2sql_run(reports, day=23, correct=1)
    latest = text2sql_run(reports, day=24, correct=3)
    text2sql_run(reports / "unfinished", day=25)
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")

    result = readme_results(
        reports,
        readme,
        rev="HEAD",
        reports_label="evals/reports",
        lister=Lister(),
        reader=Reader(reader()),
    )

    assert [headline.folder for headline in result.quoted] == [latest]
    row = (
        f"| text2sql | Execution accuracy | 0.750 | [0.301, 0.954] (Wilson) | 4 | "
        f"{STRONG} (strong) | 2026-12-24 | `evals/reports/{latest.name}` |"
    )
    assert result.text.splitlines()[6:10] == [
        START,
        "| Suite | Metric | Value | 95% interval | N | Models | Date | Report |",
        "|---|---|---|---|---|---|---|---|",
        row,
    ]
    assert result.text.endswith(f"{END}\n\n## More\n")


def test_an_unfinished_or_unverified_headline_report_is_left_out_with_why(
    tmp_path: Path,
) -> None:
    reports = tmp_path / "reports"
    unfinished = text2sql_run(reports, day=23, complete=False)
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")

    first = readme_results(reports, readme, rev="HEAD", lister=Lister(), reader=Reader(reader()))
    draft = text2sql_run(reports, day=24)
    second = readme_results(
        reports, readme, rev="HEAD", lister=Lister(), reader=Reader(reader("draft"))
    )

    assert first.skipped == [f"{unfinished.name}: not complete"]
    assert second.skipped == [
        f"{unfinished.name}: not complete",
        f"{draft.name}: not verified against HEAD (split)",
    ]
    assert second.quoted == []


def test_the_block_needs_both_markers_in_order() -> None:
    with pytest.raises(ValueError, match="needs <!-- results:start -->"):
        replace_block("# Verve\n", "block")
    with pytest.raises(ValueError, match="needs"):
        replace_block(f"{END}\n{START}\n", "block")


def calibration(tmp_path: Path) -> Path:
    (tmp_path / "REGISTRY.md").write_text(
        "| File | What | SHA-256 | Status |\n| --- | --- | --- | --- |\n"
        f"| `{PROMPT_FILE.name}` | the judge rubric | `{prompt_sha256()}` | frozen |\n",
        encoding="utf-8",
    )
    settings = EvalSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_cassette_dir=tmp_path / "cassettes",
    )
    options = JudgeOptions(
        split=Split.TEST,
        mode=RunMode.FAKE,
        anchor=ANCHOR,
        code_tree=TREE,
        items=FIXTURE,
        registry=tmp_path / "REGISTRY.md",
        reports=tmp_path / "reports",
    )
    return run_judge(settings, options).folder


def judged_rag(root: Path, calibration_run_id: str | None) -> Headline:
    rows = [
        ResultRow(
            item_id=f"rag-test-{number:03d}",
            trial=0,
            category="answerable",
            outcome="answered",
            passed=True,
            metrics={
                "recall@5": 1.0,
                "mrr@10": 1.0,
                "ndcg@10": 1.0,
                "acl_leaks": 0,
                "abstained": False,
                "should_abstain": False,
                "judged": True,
                "judge_grounded": number == 1,
                "judge_correctness": 2,
            },
            models=[],
            failure=None,
        )
        for number in (1, 2)
    ]
    quotable = {"faithfulness": False, "key_point_coverage": calibration_run_id is not None}
    standing = JudgeStanding(calibration_run_id=calibration_run_id, quotable=quotable)
    header = RunHeader(
        suite="rag",
        split="test",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"answerable": 2},
        mode="fake",
        day=date(2026, 12, 24),
        code_tree=TREE,
        anchor=ANCHOR,
    )
    record = RunRecord(
        header=header,
        started_at=datetime(2026, 12, 24, 9, tzinfo=UTC),
        metrics=rag_metrics(rows, standing=standing),
        rows=rows,
        judge=JudgeUse(
            model="qwen/qwen3.8-27b",
            prompt_sha256=prompt_sha256(),
            calibration_run_id=calibration_run_id,
        ),
    )
    folder = write_run(record, root=root)
    return Headline(folder, read_run(folder)[0])


def test_a_judged_metric_below_the_bar_says_why_it_is_not_quoted(tmp_path: Path) -> None:
    calibrated = calibration(tmp_path)
    headline = judged_rag(calibrated.parent, calibrated.name)
    kappa = next(
        metric for metric in read_run(calibrated)[0].metrics if metric.name == "kappa_grounded"
    )
    assert kappa.value is not None
    assert kappa.low is not None

    lines = results_block([headline], "evals/reports").splitlines()

    assert [line.split(" | ")[1:3] for line in lines[3:-1]] == [
        ["Recall@5", "1.000"],
        [
            "Faithfulness",
            (
                f"not quoted: judge agreement below the bar (κ = {kappa.value:.2f}, "
                f"lower bound {kappa.low:.2f})"
            ),
        ],
        ["Key-point coverage", "1.000"],
    ]


def test_a_judged_metric_without_a_calibration_is_not_quoted(tmp_path: Path) -> None:
    headline = judged_rag(tmp_path, None)

    lines = results_block([headline], "evals/reports").splitlines()

    assert [line.split(" | ")[2] for line in lines[4:-1]] == [NO_CALIBRATION, NO_CALIBRATION]


def test_check_says_whether_the_readme_holds_the_table_and_writing_fills_it(
    runner: CliRunner, tmp_path: Path
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(README, encoding="utf-8")
    reports = tmp_path / "reports"
    reports.mkdir()
    options = ["readme-results", "--reports", str(reports), "--readme", str(readme)]

    stale = runner.invoke(app, [*options, "--check"])
    written = runner.invoke(app, options)
    fresh = runner.invoke(app, [*options, "--check"])
    readme.write_text("# Verve\n", encoding="utf-8")
    unmarked = runner.invoke(app, [*options, "--check"])

    assert stale.exit_code == 1
    assert "does not hold the results table" in plain(stale.output)
    assert written.exit_code == 0, written.output
    assert "Results table: 0 reports" in plain(written.output)
    assert fresh.exit_code == 0, fresh.output
    assert "holds the results table (0 reports)" in plain(fresh.output)
    assert unmarked.exit_code == 2
    assert "The README needs" in plain(unmarked.output)
