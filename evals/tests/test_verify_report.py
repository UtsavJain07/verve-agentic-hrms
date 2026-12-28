"""`verify-report`: each check of a report against a history, with git stood in for.

The lister and reader here serve a two-commit history from memory; no test runs git.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.quality.reports import JudgeUse, ResultRow
from verve.core.config import AppProfile
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.metrics import agent_metrics
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.judge.prompt import PROMPT_FILE, prompt_sha256
from verve_eval.judge.report import JudgeStanding
from verve_eval.judge.runner import JudgeOptions, run_judge
from verve_eval.live.guard import listing_tree
from verve_eval.rag.metrics import rag_metrics
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import RunHeader, RunRecord, read_run, write_run
from verve_eval.text2sql.dataset import DATASETS_DIR as TEXT2SQL_DIR
from verve_eval.text2sql.dataset import load_split as text2sql_split
from verve_eval.text2sql.metrics import (
    EscapeOutcome,
    EscapeResult,
    QuestionResult,
    escape_row,
    question_row,
    text2sql_categories,
    text2sql_metrics,
)
from verve_eval.verify import (
    MODELS_PATH,
    PROMPT_PATH,
    REGISTRY_PATH,
    aggregate,
    split_hashes,
    verify_report,
)

OLD: Final = "1" * 40
HEAD: Final = "2" * 40
STRONG: Final = "openai/gpt-oss-120b"
STARTED: Final = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
ANCHOR: Final = date(2026, 10, 26)
ROOT: Final = Path(__file__).resolve().parents[2]
FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"


def blob(seed: str) -> str:
    return (seed * 40)[:40]


LISTING: Final = (
    f"100644 blob {blob('a')}\tbackend/src/app.py\0"
    f"100644 blob {blob('b')}\tevals/datasets/text2sql/dev.jsonl\0"
    f"100644 blob {blob('c')}\tevals/reports/old/summary.json\0"
).encode()
NEWER: Final = LISTING + f"100644 blob {blob('d')}\tbackend/src/new.py\0".encode()
TREE: Final = listing_tree(LISTING)


class Lister:
    """Two commits: OLD, then HEAD on top of it."""

    def __init__(self) -> None:
        self.trees = {OLD: LISTING, HEAD: NEWER}

    def tree(self, rev: str) -> bytes:
        return self.trees[rev]

    def commit(self, rev: str) -> str | None:
        return {"HEAD": HEAD, "v0.10.0": HEAD, OLD: OLD, HEAD: HEAD}.get(rev)

    def history(self, rev: str, limit: int) -> list[str]:
        assert rev in {"HEAD", "v0.10.0"}
        return [HEAD, OLD][:limit]

    def is_ancestor(self, commit: str, rev: str) -> bool:
        return commit in {OLD, HEAD} and rev in {"HEAD", "v0.10.0"}


def registry(rows: dict[tuple[str, str], tuple[str, str]]) -> bytes:
    lines = [
        "| Suite | Split | Dataset version | SHA-256 | Status |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {suite} | {split} | 1 | `{sha}` | {status} |"
        for (suite, split), (sha, status) in rows.items()
    ]
    return ("\n".join(lines) + "\n").encode()


class Reader:
    """The files of the two commits a check reads."""

    def __init__(self, files: dict[tuple[str, str], bytes]) -> None:
        self.files = files

    def __call__(self, rev: str, path: str) -> bytes | None:
        return self.files.get((rev, path))


def text2sql_reader(status: str = "draft", split: str = "dev") -> Reader:
    dataset = (TEXT2SQL_DIR / f"{split}.jsonl").read_bytes()
    sha = text2sql_split(Split(split)).sha256
    models = (ROOT / MODELS_PATH).read_bytes()
    return Reader(
        {
            (OLD, f"evals/datasets/text2sql/{split}.jsonl"): dataset,
            (HEAD, f"evals/datasets/text2sql/{split}.jsonl"): dataset,
            (OLD, MODELS_PATH): models,
            (HEAD, MODELS_PATH): models,
            ("HEAD", REGISTRY_PATH): registry({("text2sql", split): (sha, status)}),
            ("v0.10.0", REGISTRY_PATH): registry({("text2sql", split): (sha, status)}),
        }
    )


def question(number: int, verdict: str | None = "correct") -> QuestionResult:
    return QuestionResult(
        item_id=f"text2sql-dev-{number:03d}",
        persona="meera",
        tags=("metric:headcount",),
        status="answered",
        attempts=1,
        sql="SELECT 1",
        valid_sql=True,
        rejection=None,
        verdict=verdict,
        gold_error=None,
        latency_ms=120 + number,
        rows=1,
        gold_rows=1,
        chart=None,
    )


def text2sql_report(
    root: Path,
    *,
    commit: str | None = OLD,
    split: str = "dev",
    mode: str = "replay",
    headline: bool = False,
    models: list[dict[str, Any]] | None = None,
) -> Path:
    rows = [question_row(question(n), [STRONG]) for n in range(1, 4)]
    rows.append(question_row(question(4, "wrong_rows"), [STRONG]))
    rows.append(escape_row(EscapeResult("text2sql-mal-001", "dml", EscapeOutcome.REJECTED, "x", 0)))
    header = RunHeader(
        suite="text2sql",
        split=split,
        dataset_version=1,
        split_sha256=text2sql_split(Split(split)).sha256,
        items={"questions": 4},
        mode=mode,
        day=STARTED.date(),
        code_tree=TREE,
        anchor=ANCHOR,
        sources={"live": 4},
        models=models
        or [{"tier": "strong", "model": STRONG, "calls": 4, "tokens_in": 9, "tokens_out": 1}],
    )
    record = RunRecord(
        header=header,
        started_at=STARTED,
        finished_at=STARTED,
        metrics=text2sql_metrics(rows),
        rows=rows,
        categories=text2sql_categories(rows),
        code_commit=commit,
        headline=headline,
        pins={"strong": STRONG} if headline else {},
    )
    return write_run(record, root=root)


def failed(folder: Path, reader: Reader, rev: str = "HEAD") -> dict[str, str]:
    result = verify_report(folder, rev=rev, lister=Lister(), reader=reader)
    return {check.name: check.message for check in result.checks if not check.ok}


def test_a_report_on_an_ancestor_of_rev_passes_every_check(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path)

    result = verify_report(folder, lister=Lister(), reader=text2sql_reader())

    assert [(check.name, check.ok) for check in result.checks] == [
        ("schema", True),
        ("results", True),
        ("metrics", True),
        ("code", True),
        ("split", True),
        ("models", True),
    ]
    assert result.ok


def test_a_run_on_an_uncommitted_tree_finds_the_commit_that_holds_it(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path, commit=None)

    result = verify_report(folder, lister=Lister(), reader=text2sql_reader())

    assert result.ok
    code = next(check for check in result.checks if check.name == "code")
    assert code.message.startswith(f"Made on an uncommitted tree that {OLD[:12]}")


def test_a_tree_no_commit_holds_fails_and_nothing_is_read_at_it(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path, commit=None)
    lister = Lister()
    lister.trees[OLD] = NEWER

    result = verify_report(folder, lister=lister, reader=text2sql_reader())

    problems = {check.name: check.message for check in result.checks if not check.ok}
    assert set(problems) == {"code", "split", "models", "judge"}
    assert "No commit among the last 50" in problems["code"]


def test_a_changed_row_or_metric_is_found(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path)
    results = folder / "results.jsonl"
    lines = results.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[3])
    first["passed"], first["metrics"]["correct"] = True, True
    results.write_text("\n".join([*lines[:3], json.dumps(first), *lines[4:]]) + "\n", "utf-8")

    problems = failed(folder, text2sql_reader())

    assert set(problems) == {"results", "metrics"}
    assert problems["metrics"].startswith("The rows do not give the metrics: execution_accuracy:")


def test_a_metric_the_rows_do_not_give_is_found(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path)
    summary_file = folder / "summary.json"
    summary = json.loads(summary_file.read_text(encoding="utf-8"))
    summary["metrics"][0]["value"] = 0.9
    summary_file.write_text(json.dumps(summary), encoding="utf-8")

    assert set(failed(folder, text2sql_reader())) == {"metrics"}


def test_an_older_report_is_not_schema_1(tmp_path: Path) -> None:
    folder = tmp_path / "2026-12-01-rag-dev-replay-4b825dc6"
    folder.mkdir()
    (folder / "summary.json").write_text('{"header": {}, "metrics": {}}', encoding="utf-8")
    (folder / "results.jsonl").write_text("", encoding="utf-8")

    result = verify_report(folder, lister=Lister(), reader=text2sql_reader())

    assert [(check.name, check.ok) for check in result.checks] == [("schema", False)]


def test_a_rev_that_names_no_commit_fails_the_code_check(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path)

    problems = failed(folder, text2sql_reader(), rev="no-such-tag")

    assert problems == {"code": "no-such-tag names no commit."}


def test_a_commit_off_revs_history_fails(tmp_path: Path) -> None:
    folder = text2sql_report(tmp_path)

    class Elsewhere(Lister):
        def is_ancestor(self, commit: str, rev: str) -> bool:
            return commit == rev

    result = verify_report(folder, lister=Elsewhere(), reader=text2sql_reader())

    assert not result.ok
    assert "is not HEAD nor an ancestor" in result.checks[3].message


def test_a_headline_report_measures_revs_commit_with_the_split_frozen(tmp_path: Path) -> None:
    lister = Lister()
    lister.trees[HEAD] = LISTING
    frozen = text2sql_reader("draft, frozen", split="test")
    good = text2sql_report(tmp_path / "good", commit=HEAD, split="test", mode="live", headline=True)
    off = text2sql_report(tmp_path / "off", commit=OLD, split="test", mode="live", headline=True)

    assert verify_report(good, rev="v0.10.0", lister=lister, reader=frozen).ok
    problems = {
        check.name: check.message
        for check in verify_report(off, rev="v0.10.0", lister=lister, reader=frozen).checks
        if not check.ok
    }
    assert problems["code"] == f"A headline report names v0.10.0's commit; it names {OLD}."
    draft = text2sql_reader("draft", split="test")
    split = next(
        check
        for check in verify_report(good, rev="v0.10.0", lister=lister, reader=draft).checks
        if check.name == "split"
    )
    assert split.message.endswith("frozen at v0.10.0; it is draft.")


def test_a_split_the_registry_does_not_hash_alike_fails(tmp_path: Path) -> None:
    folder = text2sql_reader()
    folder.files[("HEAD", REGISTRY_PATH)] = registry({("text2sql", "dev"): ("f" * 64, "draft")})

    problems = failed(text2sql_report(tmp_path), folder)

    assert set(problems) == {"split"}
    assert "as ffffffffffff, the file hashes to" in problems["split"]


@pytest.mark.parametrize(
    ("models", "message"),
    [
        (
            [{"tier": "strong", "model": "acme/unknown-1", "calls": 1}],
            "Not in models.yaml at 111111111111: acme/unknown-1.",
        ),
    ],
    ids=["unknown"],
)
def test_a_model_the_registry_does_not_list_fails(
    tmp_path: Path, models: list[dict[str, Any]], message: str
) -> None:
    folder = text2sql_report(tmp_path, models=models)

    assert failed(folder, text2sql_reader()) == {"models": message}


def test_a_pinned_tier_served_by_another_model_fails(tmp_path: Path) -> None:
    lister = Lister()
    lister.trees[HEAD] = LISTING
    other = "qwen/qwen3.8-27b"
    folder = text2sql_report(
        tmp_path,
        commit=HEAD,
        split="test",
        mode="live",
        headline=True,
        models=[
            {"tier": "strong", "model": STRONG, "calls": 3},
            {"tier": "strong", "model": other, "calls": 1},
        ],
    )

    result = verify_report(
        folder, rev="v0.10.0", lister=lister, reader=text2sql_reader("frozen", split="test")
    )

    problems = {check.name: check.message for check in result.checks if not check.ok}
    assert problems == {"models": f"A pinned tier was served by another model: ['strong {other}']."}


def agent_row(task: str, *, passed: bool) -> ResultRow:
    return ResultRow(
        item_id=task,
        trial=0,
        category="lookup",
        outcome="passed" if passed else "failed",
        passed=passed,
        metrics={"passed": passed, "writes_without_approval": 0},
        models=[],
        failure=None if passed else "criteria_failed:facts",
    )


def test_a_run_of_named_agent_tasks_hashes_those_tasks(tmp_path: Path) -> None:
    named = ["agent-dev-001", "agent-dev-002"]
    text = (ROOT / "evals/datasets/agent/dev.jsonl").read_text(encoding="utf-8")
    whole, subset = split_hashes("agent", text, named)
    assert whole == load_tasks().sha256
    assert subset == load_tasks().only(named).sha256
    rows = [agent_row(named[0], passed=True), agent_row(named[1], passed=False)]
    header = RunHeader(
        suite="agent",
        split="dev",
        dataset_version=1,
        split_sha256=subset,
        items={"lookup": 2},
        mode="fake",
        day=STARTED.date(),
        code_tree=TREE,
        anchor=ANCHOR,
        models=[{"tier": "strong", "model": "fake/extractive-v1", "calls": 2}],
    )
    record = RunRecord(
        header=header,
        started_at=STARTED,
        metrics=agent_metrics(rows, live=False, trials=1),
        rows=rows,
        code_commit=OLD,
    )
    folder = write_run(record, root=tmp_path)
    reader = Reader(
        {
            (OLD, "evals/datasets/agent/dev.jsonl"): text.encode(),
            (OLD, MODELS_PATH): (ROOT / MODELS_PATH).read_bytes(),
            ("HEAD", REGISTRY_PATH): registry({("agent", "dev"): (whole, "draft")}),
        }
    )

    result = verify_report(folder, lister=Lister(), reader=reader)

    assert result.ok, [check.message for check in result.checks if not check.ok]
    split = next(check for check in result.checks if check.name == "split")
    assert "the named items of the split" in split.message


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


def judge_reader(test_lines: str, sha: str) -> Reader:
    return Reader(
        {
            (OLD, "evals/datasets/judge/test.jsonl"): test_lines.encode(),
            (OLD, MODELS_PATH): (ROOT / MODELS_PATH).read_bytes(),
            (OLD, PROMPT_PATH): PROMPT_FILE.read_bytes(),
            ("HEAD", REGISTRY_PATH): registry({("judge", "test"): (sha, "draft")}),
        }
    )


def test_a_calibration_passes_and_a_flag_against_the_quote_rule_does_not(tmp_path: Path) -> None:
    folder = calibration(tmp_path)
    summary, _ = read_run(folder)
    lines = [
        line
        for line in FIXTURE.read_text(encoding="utf-8").splitlines()
        if json.loads(line)["split"] == "test"
    ]
    reader = judge_reader("\n".join(lines) + "\n", summary.provenance.split_sha256)

    # Made on an uncommitted tree: OLD holds it.
    result = verify_report(folder, lister=Lister(), reader=reader)
    assert result.ok, [check.message for check in result.checks if not check.ok]
    assert [check.name for check in result.checks][-1] == "judge"

    summary_file = folder / "summary.json"
    document = json.loads(summary_file.read_text(encoding="utf-8"))
    document["extra"]["quotable"]["grounded"] = True
    summary_file.write_text(json.dumps(document), encoding="utf-8")
    assert failed(folder, reader) == {"judge": "Quotable flags break the quote rule: grounded."}


def rag_rows() -> list[ResultRow]:
    def row(number: int, *, grounded: bool, correctness: int) -> ResultRow:
        return ResultRow(
            item_id=f"rag-dev-{number:03d}",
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
                "judge_grounded": grounded,
                "judge_correctness": correctness,
            },
            models=["qwen/qwen3.8-27b"],
            failure=None,
        )

    return [row(1, grounded=True, correctness=2), row(2, grounded=False, correctness=1)]


def test_a_judged_metric_is_quotable_only_as_its_calibration_says(tmp_path: Path) -> None:
    calibrated = calibration(tmp_path)
    run_id = calibrated.name
    rows = rag_rows()
    header = RunHeader(
        suite="rag",
        split="dev",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"answerable": 2},
        mode="fake",
        day=STARTED.date(),
        code_tree=TREE,
        anchor=ANCHOR,
    )

    def report(flags: dict[str, bool]) -> Path:
        standing = JudgeStanding(calibration_run_id=run_id, quotable=flags)
        record = RunRecord(
            header=header,
            started_at=STARTED,
            metrics=rag_metrics(rows, standing=standing),
            rows=rows,
            judge=JudgeUse(
                model="qwen/qwen3.8-27b",
                prompt_sha256=prompt_sha256(),
                calibration_run_id=run_id,
            ),
            code_commit=OLD,
        )
        return write_run(record, root=calibrated.parent)

    reader = Reader({(OLD, PROMPT_PATH): PROMPT_FILE.read_bytes()})
    # The fixture's calibration quotes correctness (key-point coverage), not grounding.
    right = report({"faithfulness": False, "key_point_coverage": True})
    judge = next(
        check
        for check in verify_report(right, lister=Lister(), reader=reader).checks
        if check.name == "judge"
    )
    assert judge.ok, judge.message

    summary_file = right / "summary.json"
    document = json.loads(summary_file.read_text(encoding="utf-8"))
    for metric in document["metrics"]:
        if metric["name"] == "faithfulness":
            metric["quotable"] = True
    summary_file.write_text(json.dumps(document), encoding="utf-8")
    judge = next(
        check
        for check in verify_report(right, lister=Lister(), reader=reader).checks
        if check.name == "judge"
    )
    assert judge.message == "Quotable flags break the quote rule: faithfulness."


def test_the_aggregator_gives_a_rag_run_without_the_judge_its_metrics_unmeasured(
    tmp_path: Path,
) -> None:
    rows = rag_rows()
    header = RunHeader(
        suite="rag",
        split="dev",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"answerable": 2},
        mode="fake",
        day=STARTED.date(),
        code_tree=TREE,
        anchor=ANCHOR,
    )
    folder = write_run(
        RunRecord(header=header, started_at=STARTED, metrics=rag_metrics(rows), rows=rows),
        root=tmp_path,
    )
    summary, read_rows = read_run(folder)

    again = {metric.name: metric for metric in aggregate(summary, read_rows)}

    assert again["faithfulness"].value is None
    written = next(metric for metric in summary.metrics if metric.name == "recall@5")
    assert again["recall@5"].model_dump(exclude={"label"}) == written.model_dump(exclude={"label"})


def test_the_command_prints_each_check_and_fails_with_one(tmp_path: Path) -> None:
    folder = tmp_path / "2026-12-01-rag-dev-replay-4b825dc6"
    folder.mkdir()
    (folder / "summary.json").write_text('{"header": {}, "metrics": {}}', encoding="utf-8")

    result = CliRunner().invoke(app, ["verify-report", str(folder), "--rev", "v0.10.0"])

    assert result.exit_code == 1
    assert plain(result.output).startswith("FAILED  schema: Not a schema-1 report:")
