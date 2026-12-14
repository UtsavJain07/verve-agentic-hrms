"""Sending a stored file back: always as an attachment, with the type told from its content.

A browser must never render an uploaded file inside the app's origin, where a crafted file could
run script. So a download is an attachment, its type is the one the bytes were sniffed as (never
what a client once claimed), the browser may not guess another (`nosniff`), the content gets a
sandbox with nothing allowed if it is opened anyway, no cache keeps a copy, and no other site may
embed it.
"""

import unicodedata
from typing import Final
from urllib.parse import quote

from fastapi import Response

from verve.core.storage import FileKind
from verve.modules.files.uploads import EXTENSIONS, fallback_stem

DOWNLOAD_HEADERS: Final = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# Kept as they are in the quoted ASCII name; anything else outside printable ASCII is dropped,
# and the quote and backslash, which would end or escape the quoted string, too.
UNQUOTED_ASCII: Final = frozenset(chr(code) for code in range(0x20, 0x7F)) - {'"', "\\"}


def file_response(
    data: bytes, *, kind: FileKind, filename: str, default_stem: str | None = None
) -> Response:
    """Return a file as an attachment, with the headers that keep a browser from running it.

    `Content-Disposition` carries the name twice (RFC 6266): as ASCII for old clients, and in
    full, percent-encoded as UTF-8, for the others.

    Args:
        data: The file's bytes.
        kind: What the content is; it is the `Content-Type`.
        filename: The cleaned name to save it as.
        default_stem: The ASCII name's stem when nothing of the name is ASCII, such as `policy`;
            `None` for the kind's default.

    Returns:
        The response.
    """
    disposition = (
        f'attachment; filename="{ascii_filename(filename, kind, default_stem=default_stem)}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
    return Response(
        content=data,
        media_type=kind.value,
        headers={"Content-Disposition": disposition, **DOWNLOAD_HEADERS},
    )


def ascii_filename(filename: str, kind: FileKind, *, default_stem: str | None = None) -> str:
    """Return the name in printable ASCII for a quoted `filename=`, accents dropped from letters.

    A name with nothing left in ASCII, such as one written in another script, gets the default
    stem: `default_stem` when given, else the kind's, such as `resume.pdf`.
    """
    decomposed = unicodedata.normalize("NFKD", filename)
    kept = "".join(character for character in decomposed if character in UNQUOTED_ASCII)
    extension = EXTENSIONS[kind]
    stem = kept.removesuffix(extension).strip(" .")
    return f"{stem or fallback_stem(kind, default_stem)}{extension}"
