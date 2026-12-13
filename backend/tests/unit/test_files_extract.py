"""Reading a document's text: the child's parsers and normalizing, and the parent's checks.

The child's functions run in this process here. Its `main`, which limits the resources of the
process it runs in, runs only in a child: the integration tests start one.
"""

import json
import resource
import signal
import unicodedata
from collections.abc import Callable
from typing import Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from testkit import files
from verve.core.storage import FileKind
from verve.modules.files import extract as parent
from verve.modules.files import extract_child as child
from verve.modules.files.extract import (
    LOCKED_REASON,
    NO_TEXT_REASON,
    Extraction,
    ExtractionStatus,
    answer_of,
    bounded,
)
from verve.modules.files.limits import (
    EXTRACT_ADDRESS_SPACE_BYTES,
    EXTRACT_CPU_SECONDS,
    EXTRACT_MAX_CHARACTERS,
)
from verve.seed.documents import docx_parts, zip_archive

COMBINING_ACUTE: Final = chr(0x301)
E_ACUTE: Final = chr(0xE9)
LONE_SURROGATE: Final = chr(0xD800)
NO_BREAK_SPACE: Final = chr(0xA0)
STRICT_NAMESPACE: Final = "http://purl.oclc.org/ooxml/wordprocessingml/main"
# Characters that normalizing treats in a special way, mixed into the generated text.
SPECIAL: Final = st.sampled_from(
    ["\n", "\r", "\t", " ", "\x00", "\x0b", "\x85", "e", COMBINING_ACUTE, LONE_SURROGATE]
)
ANY_CHARACTER: Final = st.characters(exclude_categories=())
CPU_LIMIT: Final = (resource.RLIMIT_CPU, EXTRACT_CPU_SECONDS)
ADDRESS_SPACE_LIMIT: Final = (resource.RLIMIT_AS, EXTRACT_ADDRESS_SPACE_BYTES)


def paragraph(text: str) -> str:
    """A Word paragraph of one run holding `text`, XML escaped by the caller."""
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def document_docx(namespace: str, body: str, *, encoding: str = "UTF-8") -> bytes:
    """A Word document whose `word/document.xml` uses this namespace and encoding."""
    parts = docx_parts([])
    parts["word/document.xml"] = (
        f'<?xml version="1.0" encoding="{encoding}"?><w:document xmlns:w="{namespace}">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode(encoding)
    return zip_archive(parts)


def answer(**fields: object) -> bytes:
    """The child's answer for a one-page PDF reading `Hello`, with some fields changed."""
    whole = {"status": "parsed", "text": "Hello", "truncated": False, "pages": 1, "error": None}
    return json.dumps(whole | fields).encode()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("one\r\ntwo\rthree", "one\ntwo\nthree"),
        (f"cafe{COMBINING_ACUTE}", f"caf{E_ACUTE}"),
        ("a\x00b\x07c\x0bd\x0ce\x1bf\x7fg\x85h\x9fi", "abcdefghi"),
        ("tab\tkept", "tab\tkept"),
        (f"lone{LONE_SURROGATE}surrogate", "lonesurrogate"),
        (f"e\x00{COMBINING_ACUTE}", E_ACUTE),
        (f"line  \nnext\t\nlast{NO_BREAK_SPACE}", "line\nnext\nlast"),
        ("a\n\n\n\n\n\nb", "a\n\n\nb"),
        ("a\n\n\nb", "a\n\n\nb"),
        ("  \n  padded \n\n", "padded"),
        ("", ""),
    ],
    ids=[
        "line-breaks",
        "nfc",
        "controls",
        "tab",
        "surrogate",
        "composed-after-removal",
        "line-ends",
        "blank-lines",
        "two-blank-lines",
        "trimmed",
        "nothing",
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert child.normalize(raw) == expected


@given(st.text(SPECIAL | ANY_CHARACTER))
def test_normalized_text_is_tidy_and_stays_as_it_is(raw: str) -> None:
    text = child.normalize(raw)
    assert unicodedata.is_normalized("NFC", text)
    assert child.UNWANTED.search(text) is None
    assert "\n\n\n\n" not in text
    assert text == text.strip()
    assert all(line == line.rstrip() for line in text.split("\n"))
    assert child.normalize(text) == text


def test_finished_text_is_cut_at_the_character_limit() -> None:
    limit = EXTRACT_MAX_CHARACTERS
    whole = child.finished("x" * limit, truncated=False, pages=1)
    longer = child.finished("x" * (limit + 1), truncated=False, pages=1)
    assert whole == Extraction(ExtractionStatus.PARSED, text="x" * limit, pages=1)
    assert longer == Extraction(ExtractionStatus.PARSED, text="x" * limit, truncated=True, pages=1)


def test_finished_with_nothing_left_is_empty() -> None:
    assert child.finished(" \n\t\x00 ", truncated=True, pages=3) == Extraction(
        ExtractionStatus.EMPTY, pages=3, error=NO_TEXT_REASON
    )


def test_pdf_text_is_read_line_by_line() -> None:
    assert child.read_pdf(files.text_pdf("Hello", "World")) == Extraction(
        ExtractionStatus.PARSED, text="Hello\nWorld", pages=1
    )


@pytest.mark.parametrize(("pages", "truncated"), [(20, False), (21, True), (30, True)])
def test_only_the_first_20_pages_are_read(pages: int, truncated: bool) -> None:
    extraction = child.read_pdf(files.numbered_pages_pdf(pages))
    assert extraction.status is ExtractionStatus.PARSED
    assert extraction.pages == pages
    assert extraction.truncated is truncated
    assert extraction.text == "\n\n".join(f"Page {number}" for number in range(1, 21))


def test_pdf_text_beyond_the_character_limit_is_cut() -> None:
    extraction = child.read_pdf(files.long_text_pdf())
    assert extraction.status is ExtractionStatus.PARSED
    assert extraction.pages == 15
    assert extraction.truncated is True
    assert extraction.text is not None
    assert len(extraction.text) == EXTRACT_MAX_CHARACTERS


def test_a_scan_without_text_is_empty() -> None:
    assert child.read_pdf(files.scanned_pdf()) == Extraction(
        ExtractionStatus.EMPTY, pages=1, error=NO_TEXT_REASON
    )


def test_a_locked_pdf_is_encrypted() -> None:
    assert child.read_pdf(files.locked_pdf()) == Extraction(
        ExtractionStatus.ENCRYPTED, error=LOCKED_REASON
    )


@pytest.mark.parametrize(
    "make", [files.truncated_pdf, files.garbage_pdf], ids=["truncated", "garbage"]
)
def test_a_broken_pdf_is_unreadable(make: Callable[[], bytes]) -> None:
    extraction = child.read_pdf(make())
    assert extraction.status is ExtractionStatus.UNREADABLE
    assert extraction.text is None
    assert extraction.error is not None
    assert extraction.error.startswith("PDFium could not open it")


def test_docx_paragraphs_become_lines() -> None:
    assert child.read_docx(files.text_docx("Hello", "World")) == Extraction(
        ExtractionStatus.PARSED, text="Hello\nWorld"
    )


@pytest.mark.parametrize(
    ("body", "text"),
    [
        (
            "<w:p><w:r><w:t>Name</w:t><w:tab/><w:t>Role</w:t><w:br/><w:t>Next</w:t><w:cr/>"
            "<w:t>Last</w:t></w:r></w:p>",
            "Name\tRole\nNext\nLast",
        ),
        (
            paragraph("First") + '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/>'
            "</w:tabs></w:pPr><w:r><w:t>Second</w:t></w:r></w:p>",
            "First\nSecond",
        ),
        ('<w:p><w:r><o:t xmlns:o="urn:example">skip</o:t><w:t>keep</w:t></w:r></w:p>', "keep"),
        (paragraph("kept") + "<w:p><w:t>outside a run</w:t></w:p>", "kept"),
        (paragraph("kept") + "<w:p><w:r><w:delText>deleted</w:delText></w:r></w:p>", "kept"),
        (paragraph("&lt;b&gt; &amp; &quot;quoted&quot;"), '<b> & "quoted"'),
        (paragraph("A") + "<w:p/>" * 5 + paragraph("B"), "A\n\n\nB"),
    ],
    ids=[
        "run-breaks",
        "tab-stop",
        "other-namespace",
        "outside-a-run",
        "deleted-text",
        "escapes",
        "blank-lines",
    ],
)
def test_docx_text_comes_from_runs(body: str, text: str) -> None:
    assert child.read_docx(files.body_docx(body)) == Extraction(ExtractionStatus.PARSED, text=text)


def test_strict_open_xml_is_read_too() -> None:
    data = document_docx(STRICT_NAMESPACE, paragraph("Strict"))
    assert child.read_docx(data) == Extraction(ExtractionStatus.PARSED, text="Strict")


def test_a_docx_without_text_is_empty() -> None:
    assert child.read_docx(files.body_docx("<w:p/><w:p/>")) == Extraction(
        ExtractionStatus.EMPTY, error=NO_TEXT_REASON
    )


@pytest.mark.parametrize(("paragraphs", "truncated"), [(1000, False), (1100, True), (5000, True)])
def test_docx_text_is_cut_at_the_character_limit(paragraphs: int, truncated: bool) -> None:
    # Each paragraph is 49 characters and a line break; the last break is trimmed.
    extraction = child.read_docx(files.body_docx(paragraph("x" * 49) * paragraphs))
    assert extraction.truncated is truncated
    assert extraction.text is not None
    assert len(extraction.text) == min(50 * paragraphs - 1, EXTRACT_MAX_CHARACTERS)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (files.doctype_docx(), "declares a DOCTYPE or an entity"),
        (files.zip_bomb_docx(), "more than 200 times"),
        (files.macro_docx(), "macros"),
        (files.plain_zip(), "not a Word document"),
        (files.body_docx("<w:p><w:r><w:t>open"), "not well-formed XML"),
        (document_docx(files.WORD_NAMESPACE, paragraph("Wide"), encoding="UTF-16"), "not UTF-8"),
    ],
    ids=["doctype", "zip-bomb", "macros", "plain-zip", "broken-xml", "utf-16"],
)
def test_a_hostile_or_broken_docx_is_unreadable(data: bytes, reason: str) -> None:
    extraction = child.read_docx(data)
    assert extraction.status is ExtractionStatus.UNREADABLE
    assert extraction.text is None
    assert extraction.error is not None
    assert reason in extraction.error


def test_extract_reads_each_kind_with_its_parser() -> None:
    assert child.extract(files.text_pdf("Paper"), FileKind.PDF).text == "Paper"
    assert child.extract(files.text_docx("Words"), FileKind.DOCX).text == "Words"


@pytest.mark.parametrize(
    ("arguments", "kind"),
    [
        ([FileKind.PDF.value], FileKind.PDF),
        ([FileKind.DOCX.value], FileKind.DOCX),
        ([FileKind.PNG.value], None),
        ([], None),
        ([FileKind.PDF.value, FileKind.PDF.value], None),
    ],
    ids=["pdf", "docx", "image", "none", "two"],
)
def test_the_child_reads_only_a_kind_it_knows(arguments: list[str], kind: FileKind | None) -> None:
    assert child._kind(arguments) is kind


@pytest.mark.parametrize(("hard", "expected"), [(resource.RLIM_INFINITY, 10), (7, 7), (30, 10)])
def test_a_limit_never_goes_above_the_hard_limit(
    monkeypatch: pytest.MonkeyPatch, hard: int, expected: int
) -> None:
    calls: list[tuple[int, tuple[int, int]]] = []
    monkeypatch.setattr(resource, "getrlimit", lambda _limit: (0, hard))
    monkeypatch.setattr(resource, "setrlimit", lambda limit, values: calls.append((limit, values)))
    child._lower(resource.RLIMIT_CPU, 10)
    assert calls == [(resource.RLIMIT_CPU, (expected, expected))]


@pytest.mark.parametrize(
    ("platform", "limits"),
    [("linux", [CPU_LIMIT, ADDRESS_SPACE_LIMIT]), ("darwin", [CPU_LIMIT])],
)
def test_the_address_space_is_limited_on_linux_only(
    monkeypatch: pytest.MonkeyPatch, platform: str, limits: list[tuple[int, int]]
) -> None:
    lowered: list[tuple[int, int]] = []
    monkeypatch.setattr(child, "_lower", lambda limit, value: lowered.append((limit, value)))
    child.limit_resources(platform)
    assert lowered == limits


def test_bounded_drops_text_unless_parsed() -> None:
    extraction = Extraction(
        ExtractionStatus.UNREADABLE, text="leaked", truncated=True, pages=3, error="Broken."
    )
    assert bounded(extraction) == Extraction(ExtractionStatus.UNREADABLE, pages=3, error="Broken.")


def test_bounded_text_loses_nul_and_is_cut() -> None:
    raw = "a\x00" + "b" * EXTRACT_MAX_CHARACTERS
    extraction = bounded(Extraction(ExtractionStatus.PARSED, text=raw, pages=2, error="Ignored."))
    assert extraction == Extraction(
        ExtractionStatus.PARSED,
        text="a" + "b" * (EXTRACT_MAX_CHARACTERS - 1),
        truncated=True,
        pages=2,
    )


@pytest.mark.parametrize("text", [None, "", "\x00"], ids=["none", "nothing", "nul"])
def test_bounded_parsed_without_text_is_empty(text: str | None) -> None:
    assert bounded(Extraction(ExtractionStatus.PARSED, text=text, pages=1)) == Extraction(
        ExtractionStatus.EMPTY, pages=1, error=NO_TEXT_REASON
    )


@pytest.mark.parametrize(("pages", "kept"), [(-1, 0), (40_000, 32_767), (None, None)])
def test_bounded_pages_fit_their_column(pages: int | None, kept: int | None) -> None:
    assert bounded(Extraction(ExtractionStatus.UNREADABLE, pages=pages)).pages == kept


def test_bounded_reason_is_cut_at_200_characters() -> None:
    assert bounded(Extraction(ExtractionStatus.UNREADABLE, error="x" * 300)).error == "x" * 200


def test_answer_of_reads_the_child_answer() -> None:
    assert answer_of(answer()) == Extraction(ExtractionStatus.PARSED, text="Hello", pages=1)


@pytest.mark.parametrize(
    "output",
    [
        b"",
        b"not json",
        b"\xff",
        b"[1, 2]",
        b"[" * 100_000,
        json.dumps({"status": "parsed"}).encode(),
        answer(status="finished"),
        answer(status="timed_out"),
        answer(text=5),
        answer(truncated=1),
        answer(truncated=None),
        answer(pages=True),
        answer(pages="1"),
        answer(error=["Broken."]),
    ],
    ids=[
        "nothing",
        "not-json",
        "not-utf-8",
        "array",
        "deeply-nested",
        "missing-fields",
        "unknown-status",
        "timed-out",
        "text-number",
        "truncated-number",
        "truncated-null",
        "pages-bool",
        "pages-string",
        "error-list",
    ],
)
def test_answer_of_refuses_anything_else(output: bytes) -> None:
    assert answer_of(output) is None


def test_outcome_of_a_long_answer_is_unreadable() -> None:
    assert parent._outcome(None, 0) == Extraction(
        ExtractionStatus.UNREADABLE, error="The reader answered more than 256 KiB."
    )


def test_outcome_of_running_out_of_cpu_time_is_timed_out() -> None:
    assert parent._outcome(b"", -signal.SIGXCPU) == Extraction(
        ExtractionStatus.TIMED_OUT,
        error=f"Reading the file used more than {EXTRACT_CPU_SECONDS} seconds of CPU time.",
    )


@pytest.mark.parametrize(
    "returncode", [1, -signal.SIGKILL, -signal.SIGSEGV], ids=["exit", "killed", "crashed"]
)
def test_outcome_of_a_failed_child_is_unreadable(returncode: int) -> None:
    assert parent._outcome(answer(), returncode) == Extraction(
        ExtractionStatus.UNREADABLE,
        error=f"The reader stopped without an answer (exit status {returncode}).",
    )


def test_outcome_of_an_answer_not_understood_is_unreadable() -> None:
    assert parent._outcome(b"{}", 0) == Extraction(
        ExtractionStatus.UNREADABLE, error="The reader's answer could not be understood."
    )


def test_outcome_of_an_answer_is_kept_within_bounds() -> None:
    assert parent._outcome(answer(text="a\x00b", pages=99_999), 0) == Extraction(
        ExtractionStatus.PARSED, text="ab", pages=32_767
    )
