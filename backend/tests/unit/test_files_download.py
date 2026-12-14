"""Downloads: an attachment with the sniffed type, an RFC 6266 name and headers that sandbox it."""

import re
from typing import Final
from urllib.parse import unquote

import pytest
from hypothesis import given
from hypothesis import strategies as st

from testkit import files
from verve.core.storage import FileKind
from verve.modules.files.download import ascii_filename, file_response
from verve.modules.files.uploads import clean_filename

# RFC 6266: the quoted ASCII name, then the UTF-8 one with only RFC 5987's attr-chars unencoded.
DISPOSITION: Final = re.compile(
    r'attachment; filename="(?P<quoted>[ !#-\[\]-~]*)"; '
    r"filename\*=UTF-8''(?P<encoded>[A-Za-z0-9%!#$&+.^_`|~-]*)"
)
SAFE_HEADERS: Final = {
    "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'; sandbox",
    "cache-control": "private, no-store",
    "cross-origin-resource-policy": "same-origin",
}


def disposition_names(value: str) -> tuple[str, str]:
    """Return the quoted name and the decoded `filename*` of a Content-Disposition value."""
    match = DISPOSITION.fullmatch(value)
    assert match is not None, value
    return match["quoted"], unquote(match["encoded"], errors="strict")


@pytest.mark.parametrize("kind", [FileKind.PDF, FileKind.DOCX])
def test_a_download_is_an_attachment_of_the_sniffed_type_with_safe_headers(
    kind: FileKind,
) -> None:
    data = files.resume_file(kind)

    response = file_response(data, kind=kind, filename=clean_filename("Asha Rao", kind))

    assert response.body == data
    assert response.headers["content-type"] == kind.value
    assert response.headers["content-length"] == str(len(data))
    assert response.headers["content-disposition"].startswith("attachment; ")
    for name, value in SAFE_HEADERS.items():
        assert response.headers[name] == value


@pytest.mark.parametrize(
    ("filename", "quoted", "full"),
    [
        ("Asha Rao.pdf", "Asha Rao.pdf", "Asha Rao.pdf"),
        (
            "R\u00e9sum\u00e9 Fran\u00e7ois.pdf",
            "Resume Francois.pdf",
            "R\u00e9sum\u00e9 Fran\u00e7ois.pdf",
        ),
        ("\u5c65\u6b74\u66f8.pdf", "resume.pdf", "\u5c65\u6b74\u66f8.pdf"),
        ("100% sure; a=b, c.pdf", "100% sure; a=b, c.pdf", "100% sure; a=b, c.pdf"),
        ("emoji \U0001f600.pdf", "emoji.pdf", "emoji \U0001f600.pdf"),
    ],
)
def test_the_name_is_sent_as_ascii_and_in_full(filename: str, quoted: str, full: str) -> None:
    response = file_response(b"%PDF-1.7", kind=FileKind.PDF, filename=filename)

    assert disposition_names(response.headers["content-disposition"]) == (quoted, full)


def test_a_name_without_ascii_falls_back_to_the_kinds_default() -> None:
    assert ascii_filename("\u5c65\u6b74.docx", FileKind.DOCX) == "resume.docx"
    assert ascii_filename("\u5199\u771f.png", FileKind.PNG) == "file.png"


def test_a_route_may_name_the_stem_of_a_name_without_ascii() -> None:
    response = file_response(
        b"%PDF-1.7", kind=FileKind.PDF, filename="\u5c65\u6b74.pdf", default_stem="policy"
    )

    assert ascii_filename("\u5c65\u6b74.md", FileKind.MARKDOWN, default_stem="policy") == (
        "policy.md"
    )
    assert disposition_names(response.headers["content-disposition"]) == (
        "policy.pdf",
        "\u5c65\u6b74.pdf",
    )


@given(st.text(max_size=200), st.sampled_from([FileKind.PDF, FileKind.DOCX]))
def test_any_cleaned_name_gives_a_header_that_parses_back_to_it(name: str, kind: FileKind) -> None:
    filename = clean_filename(name, kind)

    value = file_response(b"x", kind=kind, filename=filename).headers["content-disposition"]
    quoted, full = disposition_names(value)

    assert value.isascii()
    assert full == filename
    assert quoted.isascii()
    assert quoted.endswith(".pdf" if kind is FileKind.PDF else ".docx")
