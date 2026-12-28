r"""Which code an eval run measured: the git tree id of the evaluated files, without writing to git.

`code_tree` lists the files git would commit (`git ls-files --cached --others --exclude-standard`,
read-only), leaves out `evals/reports/` and `README.md` (a report changes neither the code nor the
number), and computes the tree id git would give them, from the bytes in the working tree:

- a file's blob id is the SHA-1 of `blob <size>\0` and its bytes; a symbolic link's, of its
  target;
- its mode is `100755` when the owner may execute it, `120000` for a link, else `100644`;
- each folder's tree is its entries sorted by name, a folder's name compared as if it ended in
  `/`, each written as `<mode> <name>\0` and the 20 bytes of its id; the id is the SHA-1 of
  `tree <size>\0` and those entries, built from the deepest folders up.

The same files give the same id as `git write-tree` would, whatever the index holds; nothing is
written to `.git`.

`REGISTRY.md` names each split and file a run may depend on, with its SHA-256 and status, in
Markdown tables. `registry_rows` reads them; a status reads as schema 1's `draft`, `reviewed` or
`frozen` (`registry_status`), the older wording included: "tuned on", "draft", "draft, not frozen"
and "draft, model-free" are `draft`, and "draft, frozen" is `frozen` with its review pending.
"""

import hashlib
import os
import re
import stat
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from verve.ai.quality.reports import RegistryStatus

EMPTY_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EXCLUDED_FOLDERS: Final = ("evals/reports/",)
EXCLUDED_FILES: Final = frozenset({"README.md"})
FILE_MODE: Final = "100644"
EXECUTABLE_MODE: Final = "100755"
LINK_MODE: Final = "120000"
TREE_MODE: Final = "40000"
GIT_TIMEOUT_SECONDS: Final = 60
REGISTRY_FILE: Final = Path(__file__).resolve().parents[2] / "REGISTRY.md"
# A Markdown table's line, and the line under its header.
TABLE_LINE: Final = re.compile(r"^\|(?P<cells>.*)\|\s*$")
RULE_CELL: Final = re.compile(r"^:?-{3,}:?$")


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """A file of the tree.

    Attributes:
        path: Its path from the repository's root, with `/` between folders.
        mode: `100644`, `100755` or `120000`.
        blob: Its blob id, in hex.
    """

    path: str
    mode: str
    blob: str


def blob_id(data: bytes) -> str:
    r"""Return git's id of a blob: the SHA-1 of `blob <size>\0` and the bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def tree_id(entries: Iterable[TreeEntry]) -> str:
    """Return git's id of the tree that holds these files, its folders built bottom-up.

    Raises:
        ValueError: If a path repeats, or is both a file and a folder.
    """
    root: dict[str, object] = {}
    for entry in entries:
        *folders, name = entry.path.split("/")
        node = root
        for folder in folders:
            child = node.setdefault(folder, {})
            if not isinstance(child, dict):
                raise ValueError(f"{entry.path} lies under a file.")  # noqa: TRY004 - a bad listing
            node = child
        if name in node:
            raise ValueError(f"{entry.path} is listed twice, or is also a folder.")
        node[name] = entry
    return _tree(root)


def code_tree(repository: Path) -> str:
    """Return the tree id of the files of a repository an eval run measures (see the module).

    Raises:
        subprocess.CalledProcessError: If git cannot list the files.
    """
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],  # noqa: S607
        cwd=repository,
        capture_output=True,
        check=True,
        timeout=GIT_TIMEOUT_SECONDS,
    ).stdout
    paths = sorted({path for path in listed.decode("utf-8").split("\0") if path})
    return tree_id(_entry(repository, path) for path in paths if _measured(repository, path))


def repository_root(start: Path) -> Path:
    """Return the root of the git working tree that holds `start`."""
    shown = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],  # noqa: S607
        cwd=start,
        capture_output=True,
        check=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
    ).stdout
    return Path(shown.strip())


def _measured(repository: Path, path: str) -> bool:
    """Whether a listed path is an evaluated file: not a report, not a readme, and present."""
    if path.startswith(EXCLUDED_FOLDERS) or path in EXCLUDED_FILES:
        return False
    # A file deleted from the working tree but still in the index is not measured.
    return (repository / path).is_symlink() or (repository / path).is_file()


def _entry(repository: Path, path: str) -> TreeEntry:
    full = repository / path
    status = full.lstat()
    if stat.S_ISLNK(status.st_mode):
        target = full.readlink()
        return TreeEntry(path=path, mode=LINK_MODE, blob=blob_id(os.fsencode(target)))
    mode = EXECUTABLE_MODE if status.st_mode & stat.S_IXUSR else FILE_MODE
    return TreeEntry(path=path, mode=mode, blob=blob_id(full.read_bytes()))


def _tree(node: Mapping[str, object]) -> str:
    """Return the id of one folder's tree, its subfolders' trees computed first."""
    records: list[tuple[bytes, bytes]] = []
    for name, child in node.items():
        if isinstance(child, TreeEntry):
            records.append((name.encode(), _record(child.mode, name, child.blob)))
        else:
            assert isinstance(child, dict)  # noqa: S101 - built above from entries and folders
            records.append((name.encode() + b"/", _record(TREE_MODE, name, _tree(child))))
    body = b"".join(record for _, record in sorted(records))
    return hashlib.sha1(b"tree %d\0" % len(body) + body, usedforsecurity=False).hexdigest()


def _record(mode: str, name: str, object_id: str) -> bytes:
    return f"{mode} {name}".encode() + b"\0" + bytes.fromhex(object_id)


@dataclass(frozen=True, slots=True)
class RegistryRow:
    """A row of one of `REGISTRY.md`'s tables, by its column names.

    Attributes:
        cells: Each column's text, the code marks around a digest removed.
    """

    cells: Mapping[str, str]

    @property
    def name(self) -> tuple[str, str]:
        """`(suite, split or set)` for a split's row, or `("file", name)` for a file's."""
        if "File" in self.cells:
            return ("file", self.cells["File"])
        return (self.cells.get("Suite", ""), self.cells.get("Split") or self.cells.get("Set", ""))

    @property
    def sha256(self) -> str | None:
        """The row's SHA-256, if it has one."""
        return self.cells.get("SHA-256") or None

    @property
    def status(self) -> RegistryStatus:
        """The row's status as schema 1 reads it."""
        return registry_status(self.cells.get("Status", ""))


def registry_status(text: str) -> RegistryStatus:
    """Return a status cell as `draft`, `reviewed` or `frozen` (see the module)."""
    words = " ".join(text.casefold().split())
    if words.startswith(("frozen", "draft, frozen")):
        return "frozen"
    if words.startswith("reviewed"):
        return "reviewed"
    return "draft"


def registry_rows(text: str) -> list[RegistryRow]:
    """Return every row of every table in a registry's text, in order."""
    rows: list[RegistryRow] = []
    header: list[str] | None = None
    previous: list[str] | None = None
    for line in text.splitlines():
        match = TABLE_LINE.match(line.strip())
        if match is None:
            header = previous = None
            continue
        cells = [cell.strip().strip("`").strip() for cell in match["cells"].split("|")]
        if previous is not None and header is None and all(RULE_CELL.match(c) for c in cells):
            header = previous
        elif header is not None:
            rows.append(RegistryRow(cells=dict(zip(header, cells, strict=False))))
        previous = cells
    return rows


def registry_row(text: str, suite: str, split: str) -> RegistryRow:
    """Return the row of a suite's split or set, or of a file (`suite="file"`).

    Raises:
        LookupError: If the registry has no such row.
    """
    for row in registry_rows(text):
        if row.name == (suite, split):
            return row
    raise LookupError(f"REGISTRY.md has no row for {suite} {split}.")


def split_status(suite: str, split: str, path: Path = REGISTRY_FILE) -> RegistryStatus:
    """Return a split's status in the registry; `draft` when it has no row there."""
    try:
        return registry_row(path.read_text(encoding="utf-8"), suite, split).status
    except (OSError, LookupError):
        return "draft"
