"""The live runner's guards: what a live run may do, checked before its first call.

- A test split runs live only as the headline run (`--headline --rev REV`); the judge's test split
  is the calibration, not a measured split, and runs once it is labelled and its rubric frozen
  (`judge.runner.check_options`).
- A headline run measures exactly REV: the working tree's `code_tree` must equal REV's tree, with
  the same files left out (`provenance`), REV's commit becomes the report's `code_commit`, and
  REGISTRY's row for the split must be `frozen` at REV.
- A live run never records a test split, the judge's calibration excepted.
- `TRACE_DIR`, if set, must be inside the run's folder, so its spans stay with its report.

Every git call is read-only (`ls-tree`, `rev-parse`, `show`) and goes through an injected `Git`
function, so tests never run git.
"""

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from verve_eval.provenance import (
    EXCLUDED_FILES,
    EXCLUDED_FOLDERS,
    GIT_TIMEOUT_SECONDS,
    TreeEntry,
    registry_row,
    tree_id,
)

READ_ONLY_COMMANDS: Final = frozenset({"ls-tree", "rev-parse", "show"})
REGISTRY_PATH: Final = "evals/REGISTRY.md"
CALIBRATION_SUITE: Final = "judge"
TEST_SPLIT: Final = "test"
BLOB: Final = "blob"
COMMIT_LENGTH: Final = 40

# Runs a read-only git command (its arguments after `git`) and returns its standard output.
Git = Callable[[Sequence[str]], bytes]


class GuardError(ValueError):
    """A live run would break one of its guards."""


def read_only_git(repository: Path) -> Git:
    """Return a `Git` that runs read-only commands in a repository, and refuses any other.

    Raises:
        GuardError: From the function, for a command that is not read-only.
    """

    def run(arguments: Sequence[str]) -> bytes:
        if not arguments or arguments[0] not in READ_ONLY_COMMANDS:
            raise GuardError(f"Only read-only git commands are run, not {list(arguments)[:1]}.")
        return subprocess.run(  # noqa: S603 - fixed read-only commands, no shell
            ["git", *arguments],  # noqa: S607 - git from the PATH, as provenance uses it
            cwd=repository,
            capture_output=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
        ).stdout

    return run


@dataclass(frozen=True, slots=True)
class Headline:
    """What a headline run measures.

    Attributes:
        rev: The revision named.
        commit: Its commit id.
        tree: Its filtered tree id, equal to the working tree's.
    """

    rev: str
    commit: str
    tree: str


def rev_tree(rev: str, git: Git) -> str:
    """Return REV's tree id over the files a run measures (reports and readmes left out)."""
    return listing_tree(git(["ls-tree", "-r", "-z", "--full-tree", rev]))


def listing_tree(listed: bytes) -> str:
    """Return the tree id of a `git ls-tree -r -z --full-tree` listing, filtered like provenance."""
    entries: list[TreeEntry] = []
    for record in listed.decode("utf-8").split("\0"):
        if not record:
            continue
        meta, path = record.split("\t", 1)
        mode, kind, blob = meta.split(" ")
        if kind != BLOB or path.startswith(EXCLUDED_FOLDERS) or path in EXCLUDED_FILES:
            continue
        entries.append(TreeEntry(path=path, mode=mode, blob=blob))
    return tree_id(entries)


def rev_commit(rev: str, git: Git) -> str:
    """Return REV's commit id.

    Raises:
        GuardError: If REV names no commit.
    """
    commit = git(["rev-parse", "--verify", f"{rev}^{{commit}}"]).decode("ascii").strip()
    if len(commit) != COMMIT_LENGTH:
        raise GuardError(f"{rev} names no commit.")
    return commit


def check_live(  # noqa: PLR0913 - keyword-only: what a live run is and where it writes
    *,
    suite: str,
    split: str,
    headline: bool,
    rev: str | None,
    record: str | None,
    trace_dir: Path | None,
    run_folder: Path,
) -> None:
    """Check the guards that need no git (see the module).

    Raises:
        GuardError: If the run breaks one.
    """
    calibration = suite == CALIBRATION_SUITE
    if headline and rev is None:
        raise GuardError("A headline run names the revision it measures: --rev REV.")
    if headline and split != TEST_SPLIT:
        raise GuardError("A headline run is a live run on the test split.")
    if split == TEST_SPLIT and not headline and not calibration:
        raise GuardError("A test split runs live only as the headline run: --headline --rev REV.")
    if record is not None and split == TEST_SPLIT and not calibration:
        raise GuardError("A live run never records a test split.")
    if trace_dir is not None and not trace_dir.resolve().is_relative_to(run_folder.resolve()):
        raise GuardError(f"TRACE_DIR must be inside the run's folder, {run_folder}.")


def check_headline(*, suite: str, split: str, rev: str, working_tree: str, git: Git) -> Headline:
    """Check that the working tree is REV's and the split is frozen at REV.

    Raises:
        GuardError: If the trees differ, or the split's row is not `frozen` at REV.
    """
    commit = rev_commit(rev, git)
    tree = rev_tree(commit, git)
    if tree != working_tree:
        raise GuardError(
            f"The working tree ({working_tree[:12]}) is not {rev}'s ({tree[:12]}): a headline "
            "run measures exactly the revision it names."
        )
    registry = git(["show", f"{commit}:{REGISTRY_PATH}"]).decode("utf-8")
    try:
        status = registry_row(registry, suite, split).status
    except LookupError as missing:
        raise GuardError(str(missing)) from None
    if status != "frozen":
        raise GuardError(f"REGISTRY.md has {suite} {split} as {status} at {rev}, not frozen.")
    return Headline(rev=rev, commit=commit, tree=tree)
