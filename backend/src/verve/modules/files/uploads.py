"""Checking an upload: its size, its kind told from its content, and a clean file name.

A route names the kinds it accepts and its cap. `check_upload` reads at most one byte past the
cap, so a larger file costs no more than that, and trusts neither the name nor the type the
client sent: the kind comes from the bytes, and the name keeps only what a person would choose.
"""

import hashlib
import re
import unicodedata
from http import HTTPStatus
from typing import Final

from fastapi import UploadFile

from verve.core.errors import DomainError, ValidationFailed
from verve.core.storage import CheckedUpload, FileKind
from verve.modules.files.limits import FILENAME_MAX, MIB
from verve.modules.files.sniff import sniff

# How messages name each kind, and the extension a cleaned name gets.
LABELS: Final = {
    FileKind.PDF: "PDF",
    FileKind.DOCX: "DOCX",
    FileKind.PNG: "PNG",
    FileKind.JPEG: "JPEG",
    FileKind.MARKDOWN: "Markdown",
    FileKind.TEXT: "plain text",
}
EXTENSIONS: Final = {
    FileKind.PDF: ".pdf",
    FileKind.DOCX: ".docx",
    FileKind.PNG: ".png",
    FileKind.JPEG: ".jpg",
    FileKind.MARKDOWN: ".md",
    FileKind.TEXT: ".txt",
}
# The name's stem when nothing of the client's is left and the route names none, such as
# `resume.pdf`: resumes were the first PDF and DOCX uploads. A route for other documents names
# its own, such as `policy`.
DEFAULT_STEMS: Final = {FileKind.PDF: "resume", FileKind.DOCX: "resume"}
DEFAULT_STEM: Final = "file"
PATH_SEPARATORS: Final = re.compile(r"[/\\]")
# Quotes and slashes, and by category control, format (such as a right-to-left override, which
# could make `exe.pdf` read `fdp.exe`) and lone surrogate characters.
REMOVED_CHARACTERS: Final = frozenset("\"'/\\")
REMOVED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})
# The client's extension, replaced by the kind's: a dot and a few letters or digits at the end.
CLIENT_EXTENSION: Final = re.compile(r"\.[A-Za-z0-9]{1,8}\Z")
NAME_EDGES: Final = " ."
WORD_REFUSED: Final = "Word documents with macros or a password cannot be uploaded."


class UnsupportedFileType(DomainError):
    """The file's content is not one of the kinds the route accepts (415)."""

    status = HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    slug = "unsupported-file-type"
    title = "Unsupported file type"


class FileTooLarge(DomainError):
    """The file is larger than the route accepts (413)."""

    status = HTTPStatus.CONTENT_TOO_LARGE
    slug = "file-too-large"
    title = "File too large"


class EmptyFile(ValidationFailed):
    """The file has no content (422)."""

    slug = "empty-file"
    title = "Empty file"


async def check_upload(
    file: UploadFile,
    *,
    allowed: frozenset[FileKind],
    max_bytes: int,
    default_stem: str | None = None,
) -> CheckedUpload:
    """Read an upload of at most `max_bytes`, tell its kind by content, and clean its name.

    Args:
        file: The uploaded file.
        allowed: The kinds the route accepts.
        max_bytes: The largest file the route accepts.
        default_stem: The name's stem when nothing usable is left of the client's, such as
            `policy`; `None` keeps the kind's default (see `clean_filename`).

    Returns:
        The upload: its kind, bytes, SHA-256 digest and cleaned name.

    Raises:
        FileTooLarge: If the file is larger than `max_bytes` (413, naming the cap).
        EmptyFile: If the file has no bytes (422).
        UnsupportedFileType: If its content is none of the `allowed` kinds (415, naming them).
    """
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise FileTooLarge(f"The file is larger than {size_label(max_bytes)}, the most it may be.")
    if not data:
        raise EmptyFile("The file is empty. Choose the file again.")
    kind = sniff(data, declared_name=file.filename or "")
    if kind is None or kind not in allowed:
        raise UnsupportedFileType(unsupported_detail(allowed))
    return CheckedUpload(
        kind=kind,
        data=data,
        sha256=hashlib.sha256(data).digest(),
        filename=clean_filename(file.filename, kind, default_stem=default_stem),
    )


def clean_filename(name: str | None, kind: FileKind, *, default_stem: str | None = None) -> str:
    """Return a safe name for a file of `kind`, made from the name the client sent.

    Only the last path segment is kept, in NFC. Tabs and line breaks count as spaces; other
    control, format and surrogate characters, quotes, backslashes and slashes are removed, and
    each run of spaces becomes one. The extension
    becomes the kind's, and the name is cut to 120 characters keeping it; when nothing is left,
    the stem is `default_stem` and the kind's extension, such as `policy.md`. Without one, the
    name is `resume.pdf` or `resume.docx` (`file` and the extension for the other kinds).

    Args:
        name: The name the client sent, if any.
        kind: What the content is.
        default_stem: The stem when nothing of the name is left; `None` for the kind's default.

    Returns:
        The cleaned name.
    """
    # Tabs and line breaks separate words like spaces do, so they become spaces first.
    segment = " ".join(PATH_SEPARATORS.split(name or "")[-1].split())
    kept = "".join(
        character
        for character in segment
        if character not in REMOVED_CHARACTERS
        and unicodedata.category(character) not in REMOVED_CATEGORIES
    )
    # Normalized once the removed characters are gone, since one may sit inside a sequence.
    composed = unicodedata.normalize("NFC", " ".join(kept.split()))
    extension = EXTENSIONS[kind]
    stem = CLIENT_EXTENSION.sub("", composed).strip(NAME_EDGES)
    stem = stem[: FILENAME_MAX - len(extension)].rstrip(NAME_EDGES)
    return f"{stem or fallback_stem(kind, default_stem)}{extension}"


def fallback_stem(kind: FileKind, default_stem: str | None = None) -> str:
    """Return the stem of a name with nothing usable left: the route's, else the kind's."""
    return default_stem or DEFAULT_STEMS.get(kind, DEFAULT_STEM)


def size_label(size_bytes: int) -> str:
    """Return a size for people, such as `5 MiB`."""
    if size_bytes % MIB == 0:
        return f"{size_bytes // MIB} MiB"
    return f"{size_bytes:,} bytes"


def unsupported_detail(allowed: frozenset[FileKind]) -> str:
    """Return the message of a refused kind, naming the kinds that are accepted."""
    labels = [LABELS[kind] for kind in FileKind if kind in allowed]
    named = labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} or {labels[-1]}"
    detail = f"Upload a {named} file. Its type is told from its content, not from its name."
    if FileKind.DOCX in allowed:
        detail = f"{detail} {WORD_REFUSED}"
    return detail
