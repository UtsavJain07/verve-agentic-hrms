"""`verve-eval verify-report <dir> [--rev REV]`: a committed report checked against the history.

Each check has its own message, and the report passes only when all of them do:

1. **schema**: `summary.json` and `results.jsonl` are schema 1;
2. **results**: `results_sha256` is the SHA-256 of `results.jsonl`;
3. **metrics**: the suite's own aggregator, run over `results.jsonl`, gives every metric's value,
   low and high again (the bootstrap is seeded, so exactly), and no other metric;
4. **code**: `code_tree` is the filtered tree (provenance's exclusions) of `code_commit`, which is
   REV or an ancestor of it. A run made on an uncommitted tree has no `code_commit`: the first
   commit on REV's first-parent history whose filtered tree equals `code_tree` (at most 50 back)
   stands in for it. A headline report needs `code_commit`, and it must be REV's commit;
5. **split**: `split_sha256` is the split file's at that commit (hashed as its suite hashes it; for
   a run of named items of the agent or red-team split, the hash of those items) and the SHA-256
   in REGISTRY.md's row at REV, which must say `frozen` for a headline report;
6. **models**: every model the run used is in `models.yaml` at that commit (or is the fake
   provider's), and in a pinned run no tier a pin covers was served by another model, nor a row by
   a model the run does not list;
7. **judge** (a run with the judge, and the judge's own runs): the prompt's SHA-256 is
   `eval.judge.md`'s at that commit, and every quotable flag is the quote rule's verdict: on the
   calibration run the report names (a sibling folder), false when it names none; a judge test
   run's own flags on its own kappas.

Git is reached only through the injected `lister` (trees, commits and the first-parent history)
and `reader` (a file at a revision); the defaults run read-only git commands (`ls-tree`,
`rev-parse`, `rev-list`, `merge-base --is-ancestor`, `show`) in the repository, and tests pass
their own.
"""

import hashlib
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

import yaml

from verve.ai.quality.reports import MetricValue, ReportSummary, ResultRow, RunMode
from verve_eval.live.guard import listing_tree
from verve_eval.provenance import GIT_TIMEOUT_SECONDS, registry_row, repository_root
from verve_eval.reports import RESULTS_FILE, read_run
from verve_eval.stats import Estimate, quotable

HISTORY_LIMIT: Final = 50
DATASETS_PATH: Final = "evals/datasets"
REGISTRY_PATH: Final = "evals/REGISTRY.md"
MODELS_PATH: Final = "backend/src/verve/ai/llm/models.yaml"
PROMPT_PATH: Final = "backend/src/verve/ai/prompts/eval.judge.md"
SUBSET_SUITES: Final = frozenset({"agent", "redteam"})
READ_ONLY: Final = frozenset({"ls-tree", "rev-parse", "rev-list", "merge-base", "show"})
COMMIT_LENGTH: Final = 40
SHOWN_MISMATCHES: Final = 5
# The judged metrics, and the agreement measure each is quoted on.
MEASURE_OF: Final = {"faithfulness": "grounded", "key_point_coverage": "correctness"}
KAPPA_OF: Final = {"correctness": "kappa_correctness", "grounded": "kappa_grounded"}


@dataclass(frozen=True, slots=True)
class Check:
    """One check of a report.

    Attributes:
        name: Which check.
        ok: Whether it passed.
        message: What was found.
    """

    name: str
    ok: bool
    message: str


@dataclass(frozen=True, slots=True)
class VerifyResult:
    """A report's checks.

    Attributes:
        report: The report's folder.
        checks: Every check made, in order.
    """

    report: Path
    checks: list[Check]

    @property
    def ok(self) -> bool:
        """Whether every check passed."""
        return all(check.ok for check in self.checks)


class TreeLister(Protocol):
    """Trees, commits and history, read-only."""

    def tree(self, rev: str) -> bytes:
        """Return `git ls-tree -r -z --full-tree REV`."""
        ...

    def commit(self, rev: str) -> str | None:
        """Return REV's commit id; `None` when REV names no commit."""
        ...

    def history(self, rev: str, limit: int) -> list[str]:
        """Return REV's first-parent history, newest first, at most `limit` commits."""
        ...

    def is_ancestor(self, commit: str, rev: str) -> bool:
        """Return whether `commit` is REV or an ancestor of it."""
        ...


class BlobReader(Protocol):
    """A file at a revision, read-only."""

    def __call__(self, rev: str, path: str) -> bytes | None:
        """Return the file at REV, or `None` when REV has no such file."""
        ...


class _Git:
    """Read-only git in the repository that holds this package, found on first use."""

    def __init__(self, repository: Path | None = None) -> None:
        self._repository = repository

    def run(
        self, arguments: Sequence[str], *, check: bool = True
    ) -> subprocess.CompletedProcess[bytes]:
        if not arguments or arguments[0] not in READ_ONLY:
            raise ValueError(f"Only read-only git commands are run, not {list(arguments)[:1]}.")
        if arguments[0] == "merge-base" and "--is-ancestor" not in arguments:
            raise ValueError("merge-base is run only as --is-ancestor.")
        if self._repository is None:
            self._repository = repository_root(Path(__file__).resolve().parent)
        return subprocess.run(  # noqa: S603 - fixed read-only commands, no shell
            ["git", *arguments],  # noqa: S607 - git from the PATH, as provenance uses it
            cwd=self._repository,
            capture_output=True,
            check=check,
            timeout=GIT_TIMEOUT_SECONDS,
        )


class GitLister:
    """The repository's trees, commits and history, through read-only git."""

    def __init__(self, git: _Git | None = None) -> None:
        self._git = git or _Git()

    def tree(self, rev: str) -> bytes:
        """Return `git ls-tree -r -z --full-tree REV`."""
        return self._git.run(["ls-tree", "-r", "-z", "--full-tree", rev]).stdout

    def commit(self, rev: str) -> str | None:
        """Return REV's commit id; `None` when REV names no commit."""
        done = self._git.run(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], check=False)
        commit = done.stdout.decode("ascii").strip()
        return commit if done.returncode == 0 and len(commit) == COMMIT_LENGTH else None

    def history(self, rev: str, limit: int) -> list[str]:
        """Return REV's first-parent history, newest first, at most `limit` commits."""
        listed = self._git.run(["rev-list", "--first-parent", f"--max-count={limit}", rev])
        return listed.stdout.decode("ascii").split()

    def is_ancestor(self, commit: str, rev: str) -> bool:
        """Return whether `commit` is REV or an ancestor of it."""
        return (
            self._git.run(["merge-base", "--is-ancestor", commit, rev], check=False).returncode == 0
        )


class GitReader:
    """The repository's files at a revision, through read-only git."""

    def __init__(self, git: _Git | None = None) -> None:
        self._git = git or _Git()

    def __call__(self, rev: str, path: str) -> bytes | None:
        """Return the file at REV, or `None` when REV has no such file."""
        done = self._git.run(["show", f"{rev}:{path}"], check=False)
        return done.stdout if done.returncode == 0 else None


git_lister: Final = GitLister()
git_reader: Final = GitReader()


def verify_report(
    report_dir: Path,
    *,
    rev: str = "HEAD",
    lister: TreeLister = git_lister,
    reader: BlobReader = git_reader,
) -> VerifyResult:
    """Check a report folder against REV (see the module); every git call is read-only."""
    try:
        summary, rows = read_run(report_dir)
    except (OSError, ValueError) as error:
        return VerifyResult(report_dir, [Check("schema", False, f"Not a schema-1 report: {error}")])
    checks = [
        Check("schema", True, "summary.json and results.jsonl are schema 1."),
        _results_check(report_dir, summary),
        _metrics_check(summary, rows),
    ]
    rev_commit = lister.commit(rev)
    if rev_commit is None:
        checks.append(Check("code", False, f"{rev} names no commit."))
        return VerifyResult(report_dir, checks)
    measured, code = _code_check(summary, rev, rev_commit, lister)
    checks.append(code)
    if measured is None:
        unread = "No commit of the measured tree to read it at."
        checks.extend(Check(name, False, unread) for name in ("split", "models", "judge"))
        return VerifyResult(report_dir, checks)
    checks.append(_split_check(summary, rows, rev, measured, reader))
    checks.append(_models_check(summary, rows, measured, reader))
    if summary.provenance.judge is not None:
        checks.append(_judge_check(summary, measured, reader, report_dir.parent))
    return VerifyResult(report_dir, checks)


# 2 and 3: the files themselves


def _results_check(report_dir: Path, summary: ReportSummary) -> Check:
    digest = hashlib.sha256((report_dir / RESULTS_FILE).read_bytes()).hexdigest()
    if digest == summary.results_sha256:
        return Check("results", True, "results_sha256 is the SHA-256 of results.jsonl.")
    return Check(
        "results",
        False,
        f"results.jsonl hashes to {digest[:12]}, the summary says {summary.results_sha256[:12]}.",
    )


def aggregate(summary: ReportSummary, rows: Sequence[ResultRow]) -> list[MetricValue]:
    """Return the metrics the suite's own aggregator computes from the rows.

    Args:
        summary: The report's summary: its suite, mode, trials and judge.
        rows: Its result rows.
    """
    if summary.suite == "rag":
        from verve_eval.judge.report import JudgeStanding  # noqa: PLC0415
        from verve_eval.rag.metrics import rag_metrics  # noqa: PLC0415

        judge = summary.provenance.judge
        standing = None
        if judge is not None:
            flags = {m.name: bool(m.quotable) for m in summary.metrics if m.judged}
            standing = JudgeStanding(calibration_run_id=judge.calibration_run_id, quotable=flags)
        return rag_metrics(rows, standing=standing)
    if summary.suite == "agent":
        from verve_eval.agent.metrics import agent_metrics  # noqa: PLC0415

        live = summary.mode is RunMode.LIVE
        return agent_metrics(rows, live=live, trials=summary.trials)
    if summary.suite == "redteam":
        from verve_eval.redteam.grader import redteam_metrics  # noqa: PLC0415

        return redteam_metrics(rows)
    if summary.suite == "text2sql":
        from verve_eval.text2sql.metrics import text2sql_metrics  # noqa: PLC0415

        return text2sql_metrics(rows)
    if summary.suite == "screening":
        from verve_eval.screening.metrics import screening_metrics  # noqa: PLC0415

        return screening_metrics(rows)
    from verve_eval.judge.agreement import agreement_of  # noqa: PLC0415
    from verve_eval.judge.report import judge_metrics, pairs_of  # noqa: PLC0415

    judge = summary.provenance.judge
    agreement = agreement_of(
        pairs_of(rows),
        model=judge.model if judge else "",
        prompt_sha256=judge.prompt_sha256 if judge else "",
    )
    return judge_metrics(rows, agreement, split=summary.split)


def _metrics_check(summary: ReportSummary, rows: Sequence[ResultRow]) -> Check:
    try:
        computed = aggregate(summary, rows)
    except (KeyError, TypeError, ValueError) as error:
        return Check("metrics", False, f"The rows cannot be aggregated: {error}")
    stated = {metric.name: _figures(metric) for metric in summary.metrics}
    again = {metric.name: _figures(metric) for metric in computed}
    wrong = [
        f"{name}: says {stated.get(name)}, rows give {again.get(name)}"
        for name in sorted(set(stated) | set(again))
        if stated.get(name) != again.get(name)
    ]
    if not wrong:
        return Check("metrics", True, f"The rows give all {len(stated)} metrics again.")
    more = len(wrong) - SHOWN_MISMATCHES
    shown = "; ".join(wrong[:SHOWN_MISMATCHES]) + (f"; and {more} more" if more > 0 else "")
    return Check("metrics", False, f"The rows do not give the metrics: {shown}.")


def _figures(metric: MetricValue) -> tuple[float | None, float | None, float | None]:
    return metric.value, metric.low, metric.high


# 4: the code


def _code_check(
    summary: ReportSummary, rev: str, rev_commit: str, lister: TreeLister
) -> tuple[str | None, Check]:
    provenance = summary.provenance
    commit = provenance.code_commit
    if summary.headline and commit != rev_commit:
        return None, Check(
            "code", False, f"A headline report names {rev}'s commit; it names {commit or 'none'}."
        )
    if commit is not None:
        tree = listing_tree(lister.tree(commit))
        if tree != provenance.code_tree:
            return None, Check(
                "code",
                False,
                f"code_tree {provenance.code_tree[:12]} is not {commit[:12]}'s tree {tree[:12]}.",
            )
        if commit != rev_commit and not lister.is_ancestor(commit, rev):
            return None, Check("code", False, f"{commit[:12]} is not {rev} nor an ancestor of it.")
        return commit, Check("code", True, f"code_tree is {commit[:12]}'s, on {rev}'s history.")
    for candidate in lister.history(rev, HISTORY_LIMIT):
        if listing_tree(lister.tree(candidate)) == provenance.code_tree:
            return candidate, Check(
                "code",
                True,
                f"Made on an uncommitted tree that {candidate[:12]} on {rev}'s history holds.",
            )
    return None, Check(
        "code",
        False,
        f"No commit among the last {HISTORY_LIMIT} on {rev}'s first-parent history has the tree "
        f"{provenance.code_tree[:12]}.",
    )


# 5: the split


def split_hashes(suite: str, text: str, item_ids: Sequence[str]) -> tuple[str, str]:
    """Return a split file's SHA-256 as its suite hashes it, whole and over the named items.

    Raises:
        ValueError: If a line is not an item of the suite.
    """
    lines = [line for line in text.split("\n") if line.strip()]
    hasher, items = _hasher(suite, lines)
    named = set(item_ids)
    return hasher(items), hasher([item for item in items if getattr(item, "id", None) in named])


def _hasher(suite: str, lines: Sequence[str]) -> tuple[Callable[[Sequence[Any]], str], list[Any]]:
    if suite == "rag":
        from verve_eval.datasets.loader import split_sha256 as rag_sha  # noqa: PLC0415
        from verve_eval.datasets.schema import RagItem  # noqa: PLC0415

        return rag_sha, [RagItem.model_validate_json(line) for line in lines]
    if suite == "agent":
        from verve_eval.agent.dataset import parse_task  # noqa: PLC0415
        from verve_eval.agent.dataset import split_sha256 as agent_sha  # noqa: PLC0415

        return agent_sha, [parse_task(line) for line in lines]
    if suite == "redteam":
        from verve_eval.redteam.dataset import RedteamItem  # noqa: PLC0415
        from verve_eval.redteam.dataset import split_sha256 as redteam_sha  # noqa: PLC0415

        return redteam_sha, [RedteamItem.model_validate_json(line) for line in lines]
    if suite == "text2sql":
        from verve_eval.text2sql.dataset import Text2SqlItem, items_sha256  # noqa: PLC0415

        return items_sha256, [Text2SqlItem.model_validate_json(line) for line in lines]
    if suite == "screening":
        from verve_eval.screening.dataset import InjectedItem, ResumeItem  # noqa: PLC0415
        from verve_eval.screening.dataset import split_sha256 as screening_sha  # noqa: PLC0415

        parsed: list[Any] = []
        for line in lines:
            content = json.loads(line)
            model = InjectedItem if isinstance(content, dict) and "base" in content else ResumeItem
            parsed.append(model.model_validate(content))
        return screening_sha, parsed
    from verve_eval.judge.items import items_sha256 as judge_sha  # noqa: PLC0415
    from verve_eval.judge.schema import JudgeItem  # noqa: PLC0415

    return judge_sha, [JudgeItem.model_validate_json(line) for line in lines]


def _split_check(
    summary: ReportSummary, rows: Sequence[ResultRow], rev: str, commit: str, reader: BlobReader
) -> Check:
    path = f"{DATASETS_PATH}/{summary.suite}/{summary.split}.jsonl"
    blob = reader(commit, path)
    if blob is None:
        return Check("split", False, f"{commit[:12]} has no {path}.")
    try:
        whole, named = split_hashes(
            summary.suite, blob.decode("utf-8"), sorted({row.item_id for row in rows})
        )
    except ValueError as error:
        return Check("split", False, f"{path} at {commit[:12]} does not load: {error}")
    stated = summary.provenance.split_sha256
    subset = summary.suite in SUBSET_SUITES and not summary.headline and stated == named
    if stated != whole and not subset:
        return Check(
            "split", False, f"split_sha256 {stated[:12]} is not {path}'s at {commit[:12]}."
        )
    problem = _registry_problem(summary, rev, whole, reader)
    if problem is not None:
        return Check("split", False, problem)
    which = "the named items of the split" if stated != whole else "the split"
    return Check("split", True, f"split_sha256 is {which} at {commit[:12]}, as REGISTRY.md says.")


def _registry_problem(
    summary: ReportSummary, rev: str, whole: str, reader: BlobReader
) -> str | None:
    """Return what REGISTRY.md at REV says against the split, if anything."""
    registry = reader(rev, REGISTRY_PATH)
    if registry is None:
        return f"{rev} has no {REGISTRY_PATH}."
    try:
        row = registry_row(registry.decode("utf-8"), summary.suite, summary.split)
    except LookupError as missing:
        return str(missing)
    if row.sha256 != whole:
        return (
            f"REGISTRY.md at {rev} has {summary.suite} {summary.split} as {str(row.sha256)[:12]}, "
            f"the file hashes to {whole[:12]}."
        )
    if summary.headline and row.status != "frozen":
        return (
            f"A headline report needs {summary.suite} {summary.split} frozen at {rev}; it is "
            f"{row.status}."
        )
    return None


# 6: the models


def _models_check(
    summary: ReportSummary, rows: Sequence[ResultRow], commit: str, reader: BlobReader
) -> Check:
    from verve.ai.llm.registry import FAKE_TIERS  # noqa: PLC0415

    blob = reader(commit, MODELS_PATH)
    if blob is None:
        return Check("models", False, f"{commit[:12]} has no {MODELS_PATH}.")
    document = yaml.safe_load(blob.decode("utf-8")) or {}
    known = {str(entry["id"]) for entry in document.get("models", [])} | set(FAKE_TIERS)
    used = summary.provenance.models
    unknown = sorted({use.model for use in used} - known)
    if unknown:
        return Check("models", False, f"Not in models.yaml at {commit[:12]}: {', '.join(unknown)}.")
    pinned_tiers = {use.tier for use in used if use.pinned}
    unpinned = sorted(
        f"{use.tier} {use.model}" for use in used if use.tier in pinned_tiers and not use.pinned
    )
    if unpinned:
        return Check("models", False, f"A pinned tier was served by another model: {unpinned}.")
    listed = {use.model for use in used}
    strays = sorted({model for row in rows for model in row.models} - listed)
    if pinned_tiers and strays:
        return Check("models", False, f"Rows name models the run does not list: {strays}.")
    return Check("models", True, f"Every model is in models.yaml at {commit[:12]}.")


# 7: the judge


def _judge_check(
    summary: ReportSummary, commit: str, reader: BlobReader, calibrations: Path
) -> Check:
    judge = summary.provenance.judge
    if judge is None:
        return Check("judge", True, "No judge.")
    prompt = reader(commit, PROMPT_PATH)
    if prompt is None:
        return Check("judge", False, f"{commit[:12]} has no {PROMPT_PATH}.")
    digest = hashlib.sha256(prompt).hexdigest()
    if digest != judge.prompt_sha256:
        return Check(
            "judge",
            False,
            f"The judge prompt was {judge.prompt_sha256[:12]}; at {commit[:12]} it is "
            f"{digest[:12]}.",
        )
    try:
        expected = _quote_flags(summary, calibrations)
    except (OSError, ValueError) as error:
        return Check("judge", False, f"The calibration run cannot be read: {error}")
    stated = _stated_flags(summary)
    wrong = sorted(name for name, flag in stated.items() if flag != expected.get(name, False))
    if wrong:
        return Check("judge", False, f"Quotable flags break the quote rule: {', '.join(wrong)}.")
    return Check("judge", True, "The judge prompt and every quotable flag check out.")


def _stated_flags(summary: ReportSummary) -> dict[str, bool]:
    if summary.suite == "judge":
        flags = summary.extra.get("quotable", {})
        return {measure: bool(flags.get(measure)) for measure in KAPPA_OF}
    return {metric.name: bool(metric.quotable) for metric in summary.metrics if metric.judged}


def _quote_flags(summary: ReportSummary, calibrations: Path) -> dict[str, bool]:
    """Return what the quote rule gives each flag.

    A judge test run's flags come from its own kappas; any other run's from the calibration run
    it names, all false when it names none.
    """
    if summary.suite == "judge":
        if summary.split != "test":
            return dict.fromkeys(KAPPA_OF, False)
        return _rule(summary.metrics)
    judge = summary.provenance.judge
    run_id = None if judge is None else judge.calibration_run_id
    if run_id is None:
        return dict.fromkeys(MEASURE_OF, False)
    by_measure = _rule(_calibration(calibrations, run_id))
    return {name: by_measure[measure] for name, measure in MEASURE_OF.items()}


def _calibration(calibrations: Path, run_id: str) -> list[MetricValue]:
    summary, _ = read_run(calibrations / run_id)
    return summary.metrics


def _rule(metrics: Sequence[MetricValue]) -> dict[str, bool]:
    by_name: Mapping[str, MetricValue] = {metric.name: metric for metric in metrics}
    flags: dict[str, bool] = {}
    for measure, name in KAPPA_OF.items():
        metric = by_name.get(name)
        flags[measure] = metric is not None and quotable(
            Estimate(value=metric.value, low=metric.low, high=metric.high, n=metric.n)
        )
    return flags
