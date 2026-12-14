"""The seed's documents: built in code, the same every time, synthetic, and read back as stored."""

import io
import random
import re
import zipfile
from typing import Final

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pytest
from hypothesis import given
from hypothesis import strategies as st

from verve.core.storage import FileKind
from verve.modules.files import extract_child as child
from verve.modules.files.extract import ExtractionStatus
from verve.modules.files.sniff import sniff
from verve.seed.documents import (
    EMPLOYERS,
    INSTITUTES,
    SYNTHETIC_LINE,
    ResumeSubject,
    SeedResume,
    docx_document,
    locked_resume,
    pdf_document,
    resume,
    resume_filename,
    resume_lines,
    scanned_resume,
)

SUBJECTS: Final = (
    ResumeSubject(
        "Asha",
        "Rao",
        "asha.rao@mail.example.com",
        "Pune",
        "Senior Backend Engineer",
        "Engineering",
        ("Python", "PostgreSQL", "Kafka"),
    ),
    ResumeSubject(
        "Dev", "Iyer", "dev.iyer@mail.example.com", None, "Product Designer", "Design", ()
    ),
    ResumeSubject(
        "Noor",
        "Khan",
        "noor.khan@mail.example.com",
        "Bengaluru",
        "Financial Analyst",
        "Finance",
        ("Excel", "Forecasting"),
    ),
    # A department without wording of its own gets the general one.
    ResumeSubject(
        "Kiran", "Das", "kiran.das@mail.example.com", "Chennai", "Counsel", "Legal", ("Contracts",)
    ),
)
SUBJECT_IDS: Final = [subject.department for subject in SUBJECTS]
KINDS: Final = [FileKind.PDF, FileKind.DOCX]
DOCX_PARTS: Final = ["[Content_Types].xml", "_rels/.rels", "word/document.xml", "docProps/core.xml"]
EARLIEST_ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)
# Printable ASCII, at most 90 characters, and nothing like a year, a date or a phone number.
SHORT_LINE: Final = re.compile(r"[ -~]{1,90}")
FOUR_DIGITS: Final = re.compile(r"\d{4}")


def stored_as_read(seeded: SeedResume) -> None:
    """Check that the extractor reads the file as the seed stores it."""
    extraction = child.extract(seeded.data, seeded.kind)
    assert extraction.status is ExtractionStatus(seeded.parse_status)
    assert extraction.text == seeded.text
    assert extraction.pages == seeded.pages
    assert extraction.error == seeded.parse_error


@pytest.mark.parametrize("kind", KINDS)
def test_the_same_random_state_gives_the_same_file(kind: FileKind) -> None:
    subject = SUBJECTS[0]
    first = resume(subject, random.Random(7), kind=kind)
    assert resume(subject, random.Random(7), kind=kind) == first
    assert resume(subject, random.Random(8), kind=kind).data != first.data


def test_the_scan_and_the_locked_resume_are_the_same_every_time() -> None:
    subject = SUBJECTS[1]
    assert scanned_resume(subject) == scanned_resume(subject)
    assert locked_resume(subject, random.Random(3)) == locked_resume(subject, random.Random(3))


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("subject", SUBJECTS, ids=SUBJECT_IDS)
def test_the_extractor_reads_what_the_seed_stores(
    subject: ResumeSubject, kind: FileKind, seed: int
) -> None:
    seeded = resume(subject, random.Random(seed), kind=kind)
    assert seeded.parse_status == "parsed"
    assert seeded.pages == (1 if kind is FileKind.PDF else None)
    stored_as_read(seeded)


def test_the_scan_and_the_locked_resume_read_as_stored() -> None:
    scan = scanned_resume(SUBJECTS[0])
    locked = locked_resume(SUBJECTS[1], random.Random(3))
    assert (scan.parse_status, locked.parse_status) == ("empty", "encrypted")
    stored_as_read(scan)
    stored_as_read(locked)


@pytest.mark.parametrize("kind", KINDS)
def test_each_resume_first_says_it_is_synthetic(kind: FileKind) -> None:
    seeded = resume(SUBJECTS[2], random.Random(5), kind=kind)
    assert seeded.text is not None
    assert seeded.text.split("\n")[0] == SYNTHETIC_LINE


@given(st.integers(min_value=0, max_value=100_000), st.sampled_from(SUBJECTS))
def test_lines_are_short_printable_and_hold_no_date_or_number_like_one(
    seed: int, subject: ResumeSubject
) -> None:
    lines = resume_lines(subject, random.Random(seed))
    assert lines[0] == SYNTHETIC_LINE
    for line in lines:
        assert SHORT_LINE.fullmatch(line), line
        assert line == line.strip()
        assert FOUR_DIGITS.search(line) is None, line


@given(st.integers(min_value=0, max_value=100_000), st.sampled_from(SUBJECTS))
def test_employers_and_schools_come_from_the_fictional_lists(
    seed: int, subject: ResumeSubject
) -> None:
    lines = resume_lines(subject, random.Random(seed))
    jobs = [line for line in lines if " at " in line]
    employers = [job.split(" at ", 1)[1].rsplit(", ", 1)[0] for job in jobs]
    assert len(employers) == 2
    assert set(employers) <= set(EMPLOYERS)
    assert employers[0] != employers[1]
    education = lines[lines.index("Education") + 1]
    assert education.rsplit(", ", 1)[1] in INSTITUTES


def test_the_fictional_lists_hold_no_repeats() -> None:
    assert len(set(EMPLOYERS)) == len(EMPLOYERS)
    assert len(set(INSTITUTES)) == len(INSTITUTES)


def test_a_long_contact_line_leaves_out_the_job() -> None:
    subject = ResumeSubject(
        "Ananya",
        "Krishnamurthy",
        "ananya.krishnamurthy@mail.example.com",
        "Thiruvananthapuram",
        "Senior Customer Success Operations Manager",
        "Customer Success",
        (),
    )
    lines = resume_lines(subject, random.Random(1))
    assert lines[2] == "Thiruvananthapuram | ananya.krishnamurthy@mail.example.com"


def test_accents_are_dropped_and_other_letters_marked() -> None:
    first_name, last_name = f"Zo{chr(0xEB)}", f"{chr(0x6797)}Li"
    subject = ResumeSubject(
        first_name, last_name, "zoe.li@mail.example.com", None, "Analyst", "Finance", ()
    )
    assert resume_lines(subject, random.Random(1))[1] == "Zoe ?Li"
    assert resume_filename(subject, FileKind.DOCX) == "Zoe_?Li_Resume.docx"


def test_the_filename_names_the_person() -> None:
    assert resume_filename(SUBJECTS[0], FileKind.PDF) == "Asha_Rao_Resume.pdf"
    assert resume_filename(SUBJECTS[0], FileKind.DOCX) == "Asha_Rao_Resume.docx"


def test_a_pdf_is_minimal_and_dated_nowhere() -> None:
    data = resume(SUBJECTS[0], random.Random(1), kind=FileKind.PDF).data
    assert data.startswith(b"%PDF-1.7\n")
    assert b"/Title (Synthetic resume)" in data
    assert b"/BaseFont /Helvetica /Encoding /WinAnsiEncoding" in data
    for absent in (b"/CreationDate", b"/ModDate", b"/Filter", b"/Image"):
        assert absent not in data
    assert sniff(data, declared_name="resume.pdf") is FileKind.PDF


def test_a_pdf_may_name_its_own_title() -> None:
    data = pdf_document([["Benefits guide"]], title="Benefits guide (2026)")

    assert b"/Title (Benefits guide \\(2026\\))" in data
    assert b"Synthetic resume" not in data


def test_a_pdf_may_set_the_font_size_of_every_line_such_as_larger_headings() -> None:
    pages = [["Leave policy", "Casual leave is twelve days.", "Sick leave"], ["Holidays"]]

    data = pdf_document(pages, line_sizes=[[18, 10, 14], [14]])

    assert re.findall(rb"/F1 (\d+) Tf", data) == [b"18", b"10", b"14", b"14"]
    document = pdfium.PdfDocument(data)
    try:
        textpage = document[0].get_textpage()
        first = pdfium.raw.FPDFText_GetFontSize(textpage.raw, 0)
        last = pdfium.raw.FPDFText_GetFontSize(textpage.raw, textpage.count_chars() - 1)
        textpage.close()
    finally:
        document.close()
    assert (first, last) == (18.0, 14.0)


def test_sizes_for_every_line_give_the_same_file_as_sizes_for_the_first_lines() -> None:
    lines = resume_lines(SUBJECTS[0], random.Random(3))
    sizes = [8, 16] + [10] * (len(lines) - 2)

    assert pdf_document([lines], line_sizes=[sizes]) == pdf_document(
        [lines], first_line_sizes=(8, 16)
    )


@pytest.mark.parametrize("line_sizes", [[[18, 10]], [[18, 10, 14]], [[18, 10, 14], [14]]])
def test_line_sizes_must_give_one_size_per_line_of_every_page(line_sizes: list[list[int]]) -> None:
    with pytest.raises(ValueError, match="one font size per line"):
        pdf_document(
            [["Leave policy", "Body", "Section"], ["Holidays", "Body"]], line_sizes=line_sizes
        )


def test_a_docx_holds_the_four_parts_stored_with_a_fixed_time() -> None:
    data = resume(SUBJECTS[0], random.Random(1), kind=FileKind.DOCX).data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        core = archive.read("docProps/core.xml")
    assert [entry.filename for entry in entries] == DOCX_PARTS
    assert {entry.date_time for entry in entries} == {EARLIEST_ZIP_TIME}
    assert {entry.compress_type for entry in entries} == {zipfile.ZIP_STORED}
    assert b"<dc:title>Synthetic resume</dc:title>" in core
    assert b"dcterms" not in core
    assert sniff(data, declared_name="resume.docx") is FileKind.DOCX


def test_text_that_looks_like_markup_is_kept_as_text() -> None:
    pdf = pdf_document([["(parentheses) and \\ a backslash"]])
    docx = docx_document(["<b>bold?</b> & more"], heading=-1)
    assert child.read_pdf(pdf).text == "(parentheses) and \\ a backslash"
    assert child.read_docx(docx).text == "<b>bold?</b> & more"
