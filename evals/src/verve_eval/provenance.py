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
"""

import hashlib
import os
import stat
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

EMPTY_TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EXCLUDED_FOLDERS: Final = ("evals/reports/",)
EXCLUDED_FILES: Final = frozenset({"README.md"})
FILE_MODE: Final = "100644"
EXECUTABLE_MODE: Final = "100755"
LINK_MODE: Final = "120000"
TREE_MODE: Final = "40000"
GIT_TIMEOUT_SECONDS: Final = 60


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
