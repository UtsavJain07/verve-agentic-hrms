"""`code_tree`: git's tree id of the evaluated files, computed without writing to `.git`."""

import shutil
import subprocess
from pathlib import Path

import pytest

from verve_eval.provenance import (
    EMPTY_TREE,
    EXECUTABLE_MODE,
    FILE_MODE,
    LINK_MODE,
    TreeEntry,
    _entry,
    _measured,
    blob_id,
    code_tree,
    repository_root,
    tree_id,
)

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")


def git(*arguments: str, cwd: Path) -> bytes:
    assert GIT is not None
    return subprocess.run([GIT, *arguments], cwd=cwd, capture_output=True, check=True).stdout  # noqa: S603


def test_the_empty_tree_is_gits() -> None:
    assert tree_id([]) == EMPTY_TREE


def test_a_blob_id_is_gits() -> None:
    # `printf 'hello\n' | git hash-object --stdin`
    assert blob_id(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_entries_in_any_order_give_one_tree() -> None:
    entries = [
        TreeEntry(path="b.txt", mode=FILE_MODE, blob=blob_id(b"b")),
        TreeEntry(path="a/b.txt", mode=FILE_MODE, blob=blob_id(b"ab")),
        TreeEntry(path="a.txt", mode=FILE_MODE, blob=blob_id(b"a")),
    ]

    assert tree_id(entries) == tree_id(reversed(entries))


@needs_git
def test_head_tree_is_rebuilt_from_its_listing() -> None:
    root = repository_root(Path(__file__).resolve().parent)
    listing = git("ls-tree", "-r", "-z", "HEAD", cwd=root).decode("utf-8")
    entries = []
    for record in filter(None, listing.split("\0")):
        header, path = record.split("\t", 1)
        mode, kind, blob = header.split(" ")
        if kind == "blob":
            entries.append(TreeEntry(path=path, mode=mode, blob=blob))

    expected = git("rev-parse", "HEAD^{tree}", cwd=root).decode("utf-8").strip()

    assert tree_id(entries) == expected


@needs_git
def test_the_repository_tree_is_stable() -> None:
    root = repository_root(Path(__file__).resolve().parent)

    first = code_tree(root)

    assert len(first) == 40
    assert int(first, 16) >= 0
    assert code_tree(root) == first


def test_files_get_their_mode_and_links_their_target(tmp_path: Path) -> None:
    (tmp_path / "policy.md").write_text("Policy\n", encoding="utf-8")
    script = tmp_path / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    (tmp_path / "guide").symlink_to("policy.md")

    assert _entry(tmp_path, "policy.md") == TreeEntry("policy.md", FILE_MODE, blob_id(b"Policy\n"))
    assert _entry(tmp_path, "run.sh").mode == EXECUTABLE_MODE
    assert _entry(tmp_path, "guide") == TreeEntry("guide", LINK_MODE, blob_id(b"policy.md"))


def test_reports_the_readme_and_deleted_files_are_not_measured(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("Readme\n", encoding="utf-8")
    (tmp_path / "evals" / "reports" / "run").mkdir(parents=True)
    (tmp_path / "evals" / "reports" / "run" / "summary.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "evals" / "REGISTRY.md").write_text("Registry\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs\n", encoding="utf-8")

    assert not _measured(tmp_path, "README.md")
    assert not _measured(tmp_path, "evals/reports/run/summary.json")
    assert not _measured(tmp_path, "gone.md")
    assert _measured(tmp_path, "evals/REGISTRY.md")
    assert _measured(tmp_path, "docs/README.md")
