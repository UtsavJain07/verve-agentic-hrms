"""Resumes for the demo data, built by code at seed time: the same seed gives the same bytes.

Each resume is one page about a fictional person, and its first line says so, in the layout of
`verve.ai.recruiting.layout`. Employers come from the fixed list below and schools from the
layout's, all invented; no resume has a phone number, a birth date or a photo. Each role is
dated: the latest runs to the present (the anchor's month) and each earlier one ends the month
before the next starts, its length the number of years drawn for it, and the degree's year is
the year the first role started. The dates come from the lengths already drawn, so no other
seeded value changes.

PDFs are PDF 1.7 in Helvetica with WinAnsi encoding, one uncompressed content stream per page,
titled "Synthetic resume" (or the title a caller names) and dated nowhere. A DOCX holds the four
parts a Word document needs, stored uncompressed with a fixed timestamp, so its bytes do not
depend on the zlib build. One resume is a scan with no text and one is locked with a password, so
the pages show those outcomes as well.

The seed stores each resume's text as the extractor reads it: lines of printable ASCII with no
blank line between them, joined by newlines. A test reads a sample with the extractor and
compares.
"""

import datetime as dt
import hashlib
import html
import io
import random
import unicodedata
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from verve.ai.recruiting import layout
from verve.core.storage import FileKind
from verve.modules.files.extract import LOCKED_REASON, NO_TEXT_REASON
from verve.modules.recruiting.resumes import ParseStatus

SYNTHETIC_LINE: Final = layout.SYNTHETIC_MARKER
DOCUMENT_TITLE: Final = "Synthetic resume"

EMPLOYERS: Final = (
    "Amberline Freight Software",
    "Bramblegate Insurance Tech",
    "Cobaltwave Analytics",
    "Copperkettle Learning Co",
    "Driftwood Circuit Studios",
    "Hollowbrook Payments Lab",
    "Juniperhall Energy Data",
    "Larkspur Ledger Technologies",
    "Marigold Lantern Logistics",
    "Mooncrest Retail Platforms",
    "Quillfeather Media Labs",
    "Saffronstone Health Systems",
    "Starling Orchard Foods",
    "Tidepool Robotics Works",
)
INSTITUTES: Final = layout.INSTITUTES


@dataclass(frozen=True, slots=True)
class Field:
    """What a resume says for one kind of work.

    Attributes:
        degree: The degree it names.
        earlier_titles: Titles of an earlier, more junior job.
        achievements: Bullet points; `{n}`, `{k}`, `{p}`, `{a}` and `{b}` become numbers.
    """

    degree: str
    earlier_titles: tuple[str, ...]
    achievements: tuple[str, ...]


# By department name; any other department gets `GENERAL`.
FIELDS: Final = {
    "Engineering": Field(
        "B.Tech in Computer Science",
        ("Software Engineer", "Associate Engineer"),
        (
            "Built a billing service that handles {n} million events a day.",
            "Cut the p95 latency of the checkout API by {p}%.",
            "Moved {n} services to containers with no downtime.",
            "Led the on-call rotation for a team of {k} engineers.",
            "Wrote the test suite that caught {n} regressions before release.",
        ),
    ),
    "Product": Field(
        "MBA",
        ("Associate Product Manager", "Business Analyst"),
        (
            "Launched a pricing page that lifted trial sign-ups by {p}%.",
            "Ran {n} customer interviews a quarter to shape the roadmap.",
            "Shipped an onboarding flow used by {n} thousand people.",
            "Retired {k} features nobody used, with the support team's help.",
        ),
    ),
    "Design": Field(
        "B.Des in Interaction Design",
        ("Junior Designer", "Visual Designer"),
        (
            "Redesigned the settings screens, cutting support tickets by {p}%.",
            "Built a design system of {n} components shared by {k} teams.",
            "Ran usability tests with {n} participants each release.",
        ),
    ),
    "Sales": Field(
        "BBA in Marketing",
        ("Sales Development Representative", "Inside Sales Associate"),
        (
            "Closed {n} new accounts in a year, {p}% above target.",
            "Opened a new region with {k} reseller partners.",
            "Coached {k} account executives through their first year.",
        ),
    ),
    "Customer Success": Field(
        "B.Com",
        ("Support Specialist", "Customer Success Associate"),
        (
            "Kept gross retention at 9{k}% across {n} accounts.",
            "Cut first-response time from {a} hours to {b}.",
            "Ran quarterly reviews with {n} enterprise customers.",
        ),
    ),
    "People Ops": Field(
        "MBA in Human Resources",
        ("HR Associate", "Recruiting Coordinator"),
        (
            "Hired {n} people in a year across {k} teams.",
            "Rolled out a new review cycle to {n}0 employees.",
            "Cut the time to hire from {a} weeks to {b}.",
        ),
    ),
    "Finance": Field(
        "M.Com in Accounting",
        ("Accounts Executive", "Financial Analyst"),
        (
            "Cut the monthly close from {a} days to {b}.",
            "Built a cash forecast that stayed within {k}% for a year.",
            "Led the review of {n} vendor contracts.",
        ),
    ),
    "Operations": Field(
        "BBA in Operations",
        ("Operations Associate", "Office Coordinator"),
        (
            "Ran facilities for an office of {n}0 people.",
            "Cut vendor costs by {p}% across {k} contracts.",
            "Set up the travel desk for {n} trips a month.",
        ),
    ),
}
GENERAL: Final = Field(
    "B.A. in Economics",
    ("Associate", "Coordinator"),
    (
        "Took over a project {a} weeks late and shipped it on the new date.",
        "Wrote the playbook {k} teams now use for handovers.",
        "Trained {n} new colleagues in their first month.",
    ),
)
SUMMARIES: Final = (
    "Known for clear writing and steady delivery.",
    "Enjoys mentoring, and turning messy problems into simple plans.",
    "Comfortable with ambiguity and fast-moving teams.",
    "Cares about measurable outcomes and honest feedback.",
)
FALLBACK_SKILLS: Final = layout.FALLBACK_SKILLS

# Page layout, in points: US Letter, an inch of margin.
PAGE_WIDTH: Final = 612
PAGE_HEIGHT: Final = 792
MARGIN: Final = 72
NOTICE_SIZE: Final = 8
NAME_SIZE: Final = 16
BODY_SIZE: Final = 10
LINE_GAP: Final = 6
# The most characters of a line: about what fits the text's width at the body size.
LINE_MAX: Final = 90
FONT: Final = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
# The objects every document starts with; pages and their contents follow.
CATALOG_ID: Final = 1
PAGES_ID: Final = 2
FONT_ID: Final = 3
INFO_ID: Final = 4
FIRST_PAGE_ID: Final = 5
# A grey gradient for the scanned resume, in hex so the file stays text.
SCAN_SIDE: Final = 16
SCAN_PIXELS: Final = bytes(
    (row * SCAN_SIDE + column) % 256 for row in range(SCAN_SIDE) for column in range(SCAN_SIDE)
)
# The locked resume: the standard security handler (RC4, 40 bits) with owner and user entries
# that match no password, so a reader asks for one and none opens it.
LOCK_ENTRY_BYTES: Final = 32
LOCK_ID_BYTES: Final = 16

# The DOCX parts, stored with this timestamp, the earliest a ZIP entry can have.
ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)
UNIX_FILE: Final = 0o100644 << 16
UNIX_SYSTEM: Final = 3
XML_DECLARATION: Final = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
CONTENT_TYPES: Final = (
    XML_DECLARATION + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/docProps/core.xml" '
    'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    "</Types>"
)
PACKAGE_RELATIONSHIPS: Final = (
    XML_DECLARATION
    + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Target="word/document.xml" Type="http://schemas.openxmlformats.org/'
    'officeDocument/2006/relationships/officeDocument"/>'
    '<Relationship Id="rId2" Target="docProps/core.xml" Type="http://schemas.openxmlformats.org/'
    'package/2006/relationships/metadata/core-properties"/>'
    "</Relationships>"
)
CORE_PROPERTIES: Final = (
    XML_DECLARATION + "<cp:coreProperties "
    'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/">'
    f"<dc:title>{DOCUMENT_TITLE}</dc:title>"
    "</cp:coreProperties>"
)
WORD_NAMESPACE: Final = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
# The name's paragraph: bold, 16 points (Word counts half-points).
NAME_RUN_PROPERTIES: Final = '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr>'


@dataclass(frozen=True, slots=True)
class ResumeSubject:
    """Who a resume is about, and the kind of job it is for.

    Attributes:
        first_name: Their first name.
        last_name: Their last name.
        email: Their address, at `mail.example.com`.
        city: Where they live, if given.
        headline: The job they hold, such as `Senior Backend Engineer`.
        department: The department of the job they apply for; it picks the resume's wording.
        skills: A few skills, from that department's.
    """

    first_name: str
    last_name: str
    email: str
    city: str | None
    headline: str
    department: str
    skills: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SeedResume:
    """A resume file the seed stores, with what reading it gives.

    Attributes:
        kind: PDF or DOCX.
        data: The file's bytes.
        filename: The name it was uploaded with.
        parse_status: What the extractor makes of it: `parsed`, `empty` or `encrypted`.
        text: Its text, when `parsed`.
        pages: How many pages a readable PDF has; `None` for DOCX and the locked PDF.
        parse_error: The extractor's reason when there is no text.
    """

    kind: FileKind
    data: bytes
    filename: str
    parse_status: ParseStatus
    text: str | None
    pages: int | None
    parse_error: str | None


def resume(
    subject: ResumeSubject, rng: random.Random, *, kind: FileKind, today: dt.date
) -> SeedResume:
    """Return a readable one-page resume about `subject`, as a PDF or a DOCX.

    Args:
        subject: Who it is about.
        rng: The seed's random stream; the same state gives the same resume.
        kind: PDF or DOCX.
        today: The seed's anchor: the latest role runs to its month.

    Returns:
        The resume, with the text the extractor reads from it.
    """
    lines = resume_lines(subject, rng, today)
    is_pdf = kind is FileKind.PDF
    return SeedResume(
        kind=kind,
        data=pdf_document([lines], first_line_sizes=(NOTICE_SIZE, NAME_SIZE))
        if is_pdf
        else docx_document(lines, heading=1),
        filename=resume_filename(subject, kind),
        parse_status=ParseStatus.PARSED,
        text="\n".join(lines),
        pages=1 if is_pdf else None,
        parse_error=None,
    )


def scanned_resume(subject: ResumeSubject) -> SeedResume:
    """Return a one-page PDF holding only an image, as a scan without a text layer is."""
    return SeedResume(
        kind=FileKind.PDF,
        data=image_only_pdf(),
        filename=resume_filename(subject, FileKind.PDF),
        parse_status=ParseStatus.EMPTY,
        text=None,
        pages=1,
        parse_error=NO_TEXT_REASON,
    )


def locked_resume(subject: ResumeSubject, rng: random.Random, today: dt.date) -> SeedResume:
    """Return a resume PDF that no password opens: it has an `/Encrypt` dictionary."""
    return SeedResume(
        kind=FileKind.PDF,
        data=pdf_document([resume_lines(subject, rng, today)], locked=True),
        filename=resume_filename(subject, FileKind.PDF),
        parse_status=ParseStatus.ENCRYPTED,
        text=None,
        pages=None,
        parse_error=LOCKED_REASON,
    )


def resume_lines(subject: ResumeSubject, rng: random.Random, today: dt.date) -> list[str]:
    """Return the lines of a resume about `subject`, the synthetic notice first.

    The draws from `rng` are the same whatever `today` is: only the dates depend on it.
    Every line is printable ASCII, at most 90 characters, without spaces at either end.
    """
    field = FIELDS.get(subject.department, GENERAL)
    total_years = rng.randint(3, 15)
    recent_years = rng.randint(1, total_years - 2)
    recent_employer, earlier_employer = rng.sample(EMPLOYERS, 2)
    recent, other, earlier = (
        _achievement(template, rng) for template in rng.sample(field.achievements, 3)
    )
    contact = layout.contact_line(subject.headline, subject.city, subject.email)
    if len(contact) > LINE_MAX:
        # The summary names the job too; the address matters more here.
        contact = layout.contact_line(subject.city, subject.email)
    recent_start, earlier_start = _role_starts(today, recent_years, total_years - recent_years)
    earlier_end = layout.months_before(recent_start, 1)
    lines = [
        SYNTHETIC_LINE,
        f"{subject.first_name} {subject.last_name}",
        contact,
        layout.SUMMARY,
        f"{subject.headline} with {total_years} years of experience.",
        rng.choice(SUMMARIES),
        layout.EXPERIENCE,
        layout.role_line(subject.headline, recent_employer, recent_start, None),
        f"{layout.BULLET}{recent}",
        f"{layout.BULLET}{other}",
        layout.role_line(
            rng.choice(field.earlier_titles), earlier_employer, earlier_start, earlier_end
        ),
        f"{layout.BULLET}{earlier}",
        layout.EDUCATION,
        layout.education_line(field.degree, rng.choice(INSTITUTES), earlier_start[0]),
        layout.SKILLS,
        layout.SKILL_SEPARATOR.join(subject.skills or FALLBACK_SKILLS),
    ]
    # Lines are never wrapped, so each one is kept short enough to fit the page.
    return [_printable(line)[:LINE_MAX].rstrip() for line in lines]


def resume_filename(subject: ResumeSubject, kind: FileKind) -> str:
    """Return the name a resume was uploaded with, such as `Asha_Rao_Resume.pdf`."""
    extension = ".pdf" if kind is FileKind.PDF else ".docx"
    return _printable(f"{subject.first_name}_{subject.last_name}_Resume{extension}")


def pdf_document(  # noqa: PLR0913 - the layout's keyword options, each with a default
    pages: Sequence[Sequence[str]],
    *,
    first_line_sizes: Sequence[int] = (),
    size: int = BODY_SIZE,
    line_sizes: Sequence[Sequence[int]] | None = None,
    locked: bool = False,
    title: str = DOCUMENT_TITLE,
) -> bytes:
    """Return a PDF with one page per list of lines, written top down in Helvetica.

    Args:
        pages: Each page's lines, in printable ASCII; they are not wrapped.
        first_line_sizes: Font sizes for the first lines of each page, such as a larger name.
        size: The font size of every other line.
        line_sizes: The font size of every line, page by page, such as larger headings in a
            policy; when given, it holds one size per line and `first_line_sizes` and `size`
            are not used.
        locked: Whether the file gets an `/Encrypt` dictionary that no password opens.
        title: The title in the file's properties, in printable ASCII.

    Returns:
        The PDF's bytes.

    Raises:
        ValueError: If `line_sizes` does not hold one size per line of every page.
    """
    if line_sizes is None:
        sizes = [_page_sizes(len(lines), first_line_sizes, size) for lines in pages]
    else:
        sizes = [list(page_sizes) for page_sizes in line_sizes]
        if [len(page) for page in sizes] != [len(lines) for lines in pages]:
            raise ValueError("line_sizes must hold one font size per line of every page")
    contents = [
        _text_content(lines, page_sizes) for lines, page_sizes in zip(pages, sizes, strict=True)
    ]
    return _pdf(contents, locked=locked, title=title)


def image_only_pdf() -> bytes:
    """Return a one-page PDF that draws an image and has no text."""
    image = (
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Filter /ASCIIHexDecode /Length %d >>\nstream\n%s>\nendstream"
    )
    pixels = SCAN_PIXELS.hex().encode()
    side = PAGE_WIDTH - 2 * MARGIN
    bottom = PAGE_HEIGHT - MARGIN - side
    content = b"q %d 0 0 %d %d %d cm /Im1 Do Q" % (side, side, MARGIN, bottom)
    return _pdf([content], image=image % (SCAN_SIDE, SCAN_SIDE, len(pixels) + 1, pixels))


def docx_parts(paragraphs: Sequence[str], *, heading: int = 0) -> dict[str, bytes]:
    """Return the four parts of a Word document with one paragraph per line, by name.

    Args:
        paragraphs: The paragraphs' text.
        heading: The position of the paragraph shown as a heading (the name), counted from 0;
            any other number shows none.

    Returns:
        `[Content_Types].xml`, `_rels/.rels`, `word/document.xml` and `docProps/core.xml`.
    """
    body = "".join(
        f"<w:p><w:r>{NAME_RUN_PROPERTIES if index == heading else ''}"
        f'<w:t xml:space="preserve">{html.escape(text, quote=False)}</w:t></w:r></w:p>'
        for index, text in enumerate(paragraphs)
    )
    document = (
        f'{XML_DECLARATION}<w:document xmlns:w="{WORD_NAMESPACE}"><w:body>{body}'
        "<w:sectPr/></w:body></w:document>"
    )
    return {
        "[Content_Types].xml": CONTENT_TYPES.encode(),
        "_rels/.rels": PACKAGE_RELATIONSHIPS.encode(),
        "word/document.xml": document.encode(),
        "docProps/core.xml": CORE_PROPERTIES.encode(),
    }


def docx_document(paragraphs: Sequence[str], *, heading: int = 0) -> bytes:
    """Return a Word document with one paragraph per line; see `docx_parts`."""
    return zip_archive(docx_parts(paragraphs, heading=heading))


def zip_archive(parts: Mapping[str, bytes], *, compression: int = zipfile.ZIP_STORED) -> bytes:
    """Return a ZIP of `parts` whose bytes depend on nothing but the parts and `compression`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in parts.items():
            entry = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            entry.compress_type = compression
            entry.create_system = UNIX_SYSTEM
            entry.external_attr = UNIX_FILE
            archive.writestr(entry, data)
    return buffer.getvalue()


def _page_sizes(count: int, first_line_sizes: Sequence[int], size: int) -> list[int]:
    """Return the font size of each of a page's `count` lines: the first ones', then `size`."""
    return [
        first_line_sizes[index] if index < len(first_line_sizes) else size for index in range(count)
    ]


def _text_content(lines: Sequence[str], sizes: Sequence[int]) -> bytes:
    """Return a content stream that writes each line below the last, from the top margin."""
    commands = []
    baseline = PAGE_HEIGHT - MARGIN
    for line, line_size in zip(lines, sizes, strict=True):
        baseline -= line_size + LINE_GAP
        commands.append(
            b"BT /F1 %d Tf %d %d Td (%s) Tj ET" % (line_size, MARGIN, baseline, _pdf_string(line))
        )
    return b"\n".join(commands)


def _pdf(
    contents: Sequence[bytes],
    *,
    image: bytes | None = None,
    locked: bool = False,
    title: str = DOCUMENT_TITLE,
) -> bytes:
    """Return a PDF with one page per content stream, the image as `/Im1` on every page."""
    page_ids = [FIRST_PAGE_ID + 2 * index + 1 for index in range(len(contents))]
    extra_id = FIRST_PAGE_ID + 2 * len(contents)
    resources = b"<< /Font << /F1 %d 0 R >>" % FONT_ID
    if image is not None:
        resources += b" /XObject << /Im1 %d 0 R >>" % extra_id
    resources += b" >>"
    objects = [
        b"<< /Type /Catalog /Pages %d 0 R >>" % PAGES_ID,
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % page_id for page_id in page_ids), len(page_ids)),
        FONT,
        b"<< /Title (%s) >>" % _pdf_string(title),
    ]
    for page_id, content in zip(page_ids, contents, strict=True):
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        objects.append(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] "
            b"/Resources %s /Contents %d 0 R >>"
            % (PAGES_ID, PAGE_WIDTH, PAGE_HEIGHT, resources, page_id - 1)
        )
    trailer = b"/Root %d 0 R /Info %d 0 R" % (CATALOG_ID, INFO_ID)
    if image is not None:
        objects.append(image)
    if locked:
        objects.append(_lock_dictionary())
        file_id = _digest(b"synthetic resume id", LOCK_ID_BYTES).hex().encode()
        trailer += b" /Encrypt %d 0 R /ID [<%s> <%s>]" % (len(objects), file_id, file_id)
    return _render(objects, trailer)


def _render(objects: Sequence[bytes], trailer: bytes) -> bytes:
    """Return the file: the header, the numbered objects, the cross-reference table, the trailer."""
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table_offset = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d %s >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        trailer,
        table_offset,
    )
    return bytes(out)


def _lock_dictionary() -> bytes:
    """Return a standard security handler's dictionary whose entries match no password."""
    owner = _digest(b"synthetic resume owner", LOCK_ENTRY_BYTES).hex().encode()
    user = _digest(b"synthetic resume user", LOCK_ENTRY_BYTES).hex().encode()
    return b"<< /Filter /Standard /V 1 /R 2 /Length 40 /O <%s> /U <%s> /P -3904 >>" % (owner, user)


def _digest(label: bytes, size: int) -> bytes:
    return hashlib.sha256(label).digest()[:size]


def _pdf_string(text: str) -> bytes:
    """Return text as a PDF literal string's body: ASCII, backslashes and parentheses escaped."""
    raw = text.encode("ascii")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _printable(text: str) -> str:
    """Return text in printable ASCII with single spaces: accents dropped, anything else `?`."""
    letters = unicodedata.normalize("NFKD", text)
    unaccented = "".join(character for character in letters if not unicodedata.combining(character))
    ascii_text = "".join(character if " " <= character <= "~" else "?" for character in unaccented)
    return " ".join(ascii_text.split())


def _achievement(template: str, rng: random.Random) -> str:
    """Fill a bullet point's numbers."""
    longer = rng.randint(6, 12)
    return template.format(
        n=rng.randint(2, 40),
        k=rng.randint(3, 9),
        p=rng.randint(8, 45),
        a=longer,
        b=rng.randint(2, longer - 3),
    )


def _role_starts(
    today: dt.date, recent_years: int, earlier_years: int
) -> tuple[layout.Month, layout.Month]:
    """Return the first months of the latest and the earlier role.

    The latest role runs to `today`'s month and the earlier one ends the month before it
    starts, each lasting its whole number of years, so together they cover the total exactly.
    """
    this_month = (today.year, today.month)
    recent_start = layout.months_before(this_month, recent_years * layout.MONTHS_A_YEAR - 1)
    earlier_start = layout.months_before(recent_start, earlier_years * layout.MONTHS_A_YEAR)
    return recent_start, earlier_start
