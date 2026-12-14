"""The demo company's policy library: 15 synthetic policies, ingested as uploads are.

Each policy's source is Markdown in `seed/policies/`. Most are stored as Markdown; the travel and
compensation policies as Word documents and the benefits guide as a PDF, built here from the same
sources (Word: title and heading styles, bullet and numbered lists, tables; PDF: Helvetica,
headings in larger sizes, a running footer on every page). The seed reads each file as ingestion
does: parsed in the limited child process, cut into passages with their contextual headers, and
embedded through the gateway it is given, 32 passages a call. A refusal of the gateway leaves the
remaining passages without a vector, for `embed_pending`; a missing recording raises.

Dates follow the anchor. Most policies took effect on 1 April of the anchor's financial year, the
holiday calendar on 1 January of its year. The leave policy's first version took effect a year
before its second, which superseded it; the remote work policy's first version took effect on
1 July of the previous year, and its second, published, takes effect on the first day of the
month after the anchor. Meera uploaded and published every version before the anchor, and Meera
or Rohan owns each policy. Four are restricted: the on-call policy to Engineering, the manager
handbook to managers, the compensation guidelines to HR and the Pune office guide to that office.

Rows only, as the services leave them: the stored files, documents, versions and passages, with
the audience copies, `published` and `listed` kept consistent; no events and no audit. Its random
and id streams are its own, and a policy whose `doc_key` is taken already is left out.
"""

import asyncio
import hashlib
import html
import random
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.llm import Gateway
from verve.ai.llm.types import BudgetClass, CallContext, EmbedKind, Purpose
from verve.core.clock import COMPANY_TZ
from verve.core.db import session_clock
from verve.core.ids import IdFactory
from verve.core.security import Role
from verve.core.storage import FileKind
from verve.modules.files.models import StoredFileRow
from verve.modules.identity.models import User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.knowledge.chunker import PlannedChunk, chunk_document
from verve.modules.knowledge.ingest import REFUSALS
from verve.modules.knowledge.limits import EMBED_BATCH_SIZE
from verve.modules.knowledge.models import (
    DocumentCategory,
    DocumentChunkRow,
    DocumentRow,
    DocumentVersionRow,
    IngestStatus,
    VersionStatus,
)
from verve.modules.knowledge.parse import ParsedDocument, ParseStatus, parse_document
from verve.modules.org.models import Department, Location
from verve.seed.documents import (
    LINE_GAP,
    MARGIN,
    PACKAGE_RELATIONSHIPS,
    PAGE_HEIGHT,
    WORD_NAMESPACE,
    XML_DECLARATION,
    pdf_document,
    zip_archive,
)

POLICY_SOURCES: Final = Path(__file__).resolve().parent / "policies"
COMPANY_NAME: Final = "Azulejo Labs"
ENGINEERING: Final = "ENG"
PUNE: Final = "Pune"
# Parses run in child processes; this many at a time.
PARSE_CONCURRENCY: Final = 4
# A version is published this many days before it takes effect, and at least the second range's
# days before the anchor; it was uploaded the third range's days before that.
PUBLISHED_BEFORE_EFFECT_DAYS: Final = (7, 21)
PUBLISHED_BEFORE_ANCHOR_DAYS: Final = (3, 9)
UPLOADED_BEFORE_PUBLISHED_DAYS: Final = (1, 5)
WORKING_HOURS: Final = (10, 17)
# The ingestion job picked an upload up this many seconds after it; the stage times it records.
QUEUE_SECONDS: Final = (2, 20)
STAGE_MS: Final = {"ms_parse": (150, 900), "ms_chunk": (2, 30), "ms_embed": (80, 600)}
# When the nightly job supersedes a version (00:25 in the company's time zone).
SUPERSEDED_AT: Final = time(0, 25)
# The services' row versions: a published version and its document were updated once, when it was
# published; a superseded one once more.
PUBLISHED_ROW_VERSION: Final = 2
SUPERSEDED_ROW_VERSION: Final = 3


class Effect(StrEnum):
    """When a seeded version takes effect, relative to the anchor."""

    FINANCIAL_YEAR = "financial_year"  # 1 April of the anchor's financial year
    PREVIOUS_FINANCIAL_YEAR = "previous_financial_year"  # 1 April a year before that
    CALENDAR_YEAR = "calendar_year"  # 1 January of the anchor's year
    PREVIOUS_JULY = "previous_july"  # 1 July of the year before the anchor's
    NEXT_MONTH = "next_month"  # the first day of the month after the anchor


@dataclass(frozen=True, slots=True)
class SeedVersion:
    """A version of a seeded policy.

    Attributes:
        source: The Markdown source's file name in `seed/policies/`.
        effect: When it takes effect.
        change_note: What changed since the previous version.
    """

    source: str
    effect: Effect = Effect.FINANCIAL_YEAR
    change_note: str | None = None


@dataclass(frozen=True, slots=True)
class SeedPolicy:
    """A policy of the seeded library.

    Attributes:
        doc_key: Its stable key, also the source's file name without `.md`.
        title: Its title, the source's first heading.
        category: What it is about.
        versions: Its versions, in order of number and of the days they take effect.
        kind: The kind of file uploaded.
        owner: Who owns it.
        roles: The roles it is meant for; empty for everyone.
        department: The code of the department it is meant for.
        city: The city of the office it is meant for.
    """

    doc_key: str
    title: str
    category: DocumentCategory
    versions: tuple[SeedVersion, ...]
    kind: FileKind = FileKind.MARKDOWN
    owner: Persona = Persona.MEERA
    roles: tuple[Role, ...] = ()
    department: str | None = None
    city: str | None = None


def _first(doc_key: str, effect: Effect = Effect.FINANCIAL_YEAR) -> tuple[SeedVersion, ...]:
    return (SeedVersion(f"{doc_key}.md", effect),)


POLICIES: Final = (
    SeedPolicy(
        "leave-policy",
        "Leave policy",
        DocumentCategory.LEAVE,
        (
            SeedVersion("leave-policy.v1.md", Effect.PREVIOUS_FINANCIAL_YEAR),
            SeedVersion(
                "leave-policy.md",
                Effect.FINANCIAL_YEAR,
                "A higher carry-forward limit for earned leave, a medical certificate from the "
                "third day of sick leave, and longer paternity leave.",
            ),
        ),
    ),
    SeedPolicy(
        "attendance-policy",
        "Attendance and working hours",
        DocumentCategory.ATTENDANCE,
        _first("attendance-policy"),
    ),
    SeedPolicy(
        "remote-work-policy",
        "Remote work policy",
        DocumentCategory.REMOTE_WORK,
        (
            SeedVersion("remote-work-policy.md", Effect.PREVIOUS_JULY),
            SeedVersion(
                "remote-work-policy.v2.md",
                Effect.NEXT_MONTH,
                "A third remote day each week and a single collaboration day.",
            ),
        ),
    ),
    SeedPolicy(
        "travel-expense-policy",
        "Travel and expense policy",
        DocumentCategory.TRAVEL_EXPENSE,
        _first("travel-expense-policy"),
        kind=FileKind.DOCX,
    ),
    SeedPolicy(
        "code-of-conduct", "Code of conduct", DocumentCategory.CONDUCT, _first("code-of-conduct")
    ),
    SeedPolicy(
        "posh-policy",
        "Prevention of sexual harassment policy",
        DocumentCategory.CONDUCT,
        _first("posh-policy"),
    ),
    SeedPolicy(
        "benefits-guide",
        "Benefits guide",
        DocumentCategory.BENEFITS,
        _first("benefits-guide"),
        kind=FileKind.PDF,
    ),
    SeedPolicy("payroll-faq", "Payroll FAQ", DocumentCategory.PAYROLL, _first("payroll-faq")),
    SeedPolicy(
        "it-security-policy",
        "IT and information security policy",
        DocumentCategory.IT_SECURITY,
        _first("it-security-policy"),
        owner=Persona.ROHAN,
    ),
    SeedPolicy(
        "holiday-calendar",
        "Holiday calendar",
        DocumentCategory.OFFICE,
        _first("holiday-calendar", Effect.CALENDAR_YEAR),
    ),
    SeedPolicy(
        "onboarding-guide",
        "New joiner guide",
        DocumentCategory.ONBOARDING,
        _first("onboarding-guide"),
    ),
    SeedPolicy(
        "on-call-policy",
        "On-call policy",
        DocumentCategory.ON_CALL,
        _first("on-call-policy"),
        owner=Persona.ROHAN,
        department=ENGINEERING,
    ),
    SeedPolicy(
        "manager-handbook",
        "Manager handbook",
        DocumentCategory.MANAGEMENT,
        _first("manager-handbook"),
        roles=(Role.MANAGER,),
    ),
    SeedPolicy(
        "compensation-guidelines",
        "Compensation guidelines",
        DocumentCategory.COMPENSATION,
        _first("compensation-guidelines"),
        kind=FileKind.DOCX,
        roles=(Role.HR,),
    ),
    SeedPolicy(
        "pune-office-guide",
        "Pune office guide",
        DocumentCategory.OFFICE,
        _first("pune-office-guide"),
        city=PUNE,
    ),
)


def effective_date(effect: Effect, anchor: date) -> date:
    """Return the day a version with `effect` takes effect, for a company anchored at `anchor`."""
    financial_year = anchor.year if anchor.month >= 4 else anchor.year - 1  # noqa: PLR2004 - April
    match effect:
        case Effect.FINANCIAL_YEAR:
            return date(financial_year, 4, 1)
        case Effect.PREVIOUS_FINANCIAL_YEAR:
            return date(financial_year - 1, 4, 1)
        case Effect.CALENDAR_YEAR:
            return date(anchor.year, 1, 1)
        case Effect.PREVIOUS_JULY:
            return date(anchor.year - 1, 7, 1)
        case Effect.NEXT_MONTH:
            return (anchor.replace(day=1) + timedelta(days=32)).replace(day=1)


def policy_source(name: str) -> str:
    """Return a policy source's Markdown, by its file name in `seed/policies/`."""
    return (POLICY_SOURCES / name).read_text(encoding="utf-8")


def policy_file(source: str, kind: FileKind, title: str) -> bytes:
    """Return the file a policy is uploaded as, built from its Markdown source.

    Args:
        source: The Markdown.
        kind: Markdown, a Word document or a PDF.
        title: The policy's title, for the file's properties and the PDF's footer.

    Returns:
        The file's bytes; the same arguments give the same bytes.
    """
    match kind:
        case FileKind.DOCX:
            return policy_docx(source, title)
        case FileKind.PDF:
            return policy_pdf(source, title)
        case _:
            return source.encode("utf-8")


# The sources' Markdown, as far as the policies use it


class PieceKind(StrEnum):
    """What a piece of a policy's source is."""

    TITLE = "title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    BULLET = "bullet"
    NUMBERED = "numbered"
    TABLE = "table"


@dataclass(frozen=True, slots=True)
class Piece:
    """A piece of a policy's source.

    Attributes:
        kind: What it is.
        text: Its text; a list item's without its marker.
        level: A heading's number of `#` marks.
        number: A numbered item's number.
        rows: A table's rows of cells, the header row first.
    """

    kind: PieceKind
    text: str = ""
    level: int = 0
    number: int = 0
    rows: tuple[tuple[str, ...], ...] = ()


SOURCE_HEADING: Final = re.compile(r"(#{1,6})[ \t]+(.+)")
SOURCE_BULLET: Final = re.compile(r"[-*][ \t]+(.+)")
SOURCE_NUMBERED: Final = re.compile(r"(\d{1,3})\.[ \t]+(.+)")
TABLE_RULE: Final = re.compile(r"\|?(?:[ \t]*:?-{3,}:?[ \t]*\|?)+")


def source_pieces(source: str) -> list[Piece]:
    """Return the pieces of a policy's Markdown: headings, paragraphs, list items and tables.

    The sources use a small part of Markdown: ATX headings, paragraphs (their lines joined),
    `-` and `n.` list items on one line each, and pipe tables; nothing inline.
    """
    pieces: list[Piece] = []
    paragraph: list[str] = []
    rows: list[tuple[str, ...]] = []
    for raw in source.splitlines():
        line = raw.strip()
        piece = _line_piece(line)
        if piece is not None or not line or line.startswith("|"):
            _close_paragraph(pieces, paragraph)
        if not line.startswith("|"):
            _close_table(pieces, rows)
        if line.startswith("|"):
            if not TABLE_RULE.fullmatch(line):
                rows.append(tuple(cell.strip() for cell in line.strip("|").split("|")))
        elif piece is not None:
            pieces.append(piece)
        elif line:
            paragraph.append(line)
    _close_paragraph(pieces, paragraph)
    _close_table(pieces, rows)
    return pieces


def _line_piece(line: str) -> Piece | None:
    """Return the heading or list item a line is, or `None` for text or a blank line."""
    if heading := SOURCE_HEADING.fullmatch(line):
        level = len(heading.group(1))
        kind = PieceKind.TITLE if level == 1 else PieceKind.HEADING
        return Piece(kind, heading.group(2).strip(), level=level)
    if bullet := SOURCE_BULLET.fullmatch(line):
        return Piece(PieceKind.BULLET, bullet.group(1))
    if numbered := SOURCE_NUMBERED.fullmatch(line):
        return Piece(PieceKind.NUMBERED, numbered.group(2), number=int(numbered.group(1)))
    return None


def _close_paragraph(pieces: list[Piece], lines: list[str]) -> None:
    if lines:
        pieces.append(Piece(PieceKind.PARAGRAPH, " ".join(lines)))
        lines.clear()


def _close_table(pieces: list[Piece], rows: list[tuple[str, ...]]) -> None:
    if rows:
        pieces.append(Piece(PieceKind.TABLE, rows=tuple(rows)))
        rows.clear()


# Word documents

WORD_MAIN_TYPE: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml"
DOCX_CONTENT_TYPES: Final = (
    XML_DECLARATION + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    f'<Override PartName="/word/document.xml" ContentType="{WORD_MAIN_TYPE}.document.main+xml"/>'
    f'<Override PartName="/word/styles.xml" ContentType="{WORD_MAIN_TYPE}.styles+xml"/>'
    f'<Override PartName="/word/numbering.xml" ContentType="{WORD_MAIN_TYPE}.numbering+xml"/>'
    '<Override PartName="/docProps/core.xml" '
    'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    "</Types>"
)
RELATIONSHIP_TYPES: Final = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DOCUMENT_RELATIONSHIPS: Final = (
    XML_DECLARATION
    + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    f'<Relationship Id="rId1" Type="{RELATIONSHIP_TYPES}/styles" Target="styles.xml"/>'
    f'<Relationship Id="rId2" Type="{RELATIONSHIP_TYPES}/numbering" Target="numbering.xml"/>'
    "</Relationships>"
)
# Sizes in half-points; indents in twentieths of a point.
DOCX_STYLES: Final = (
    f'{XML_DECLARATION}<w:styles xmlns:w="{WORD_NAMESPACE}">'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    '<w:pPr><w:spacing w:after="120"/></w:pPr><w:rPr><w:sz w:val="21"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
    '<w:pPr><w:spacing w:after="240"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:sz w:val="52"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
    '<w:pPr><w:keepNext/><w:spacing w:before="240"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:b/><w:sz w:val="30"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
    '<w:pPr><w:keepNext/><w:spacing w:before="200"/><w:outlineLvl w:val="1"/></w:pPr>'
    '<w:rPr><w:b/><w:sz w:val="25"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="720"/></w:pPr></w:style>'
    '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr>'
    '<w:tblBorders><w:top w:val="single" w:sz="4"/><w:left w:val="single" w:sz="4"/>'
    '<w:bottom w:val="single" w:sz="4"/><w:right w:val="single" w:sz="4"/>'
    '<w:insideH w:val="single" w:sz="4"/><w:insideV w:val="single" w:sz="4"/></w:tblBorders>'
    "</w:tblPr></w:style>"
    "</w:styles>"
)
BULLET_MARK: Final = chr(0x2022)
BULLET_LIST: Final = 1
LIST_INDENT: Final = '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr>'
DOCX_LIST_KINDS: Final = (
    f'<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
    f'<w:numFmt w:val="bullet"/><w:lvlText w:val="{BULLET_MARK}"/><w:lvlJc w:val="left"/>'
    f"{LIST_INDENT}</w:lvl></w:abstractNum>"
    '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
    '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
    f"{LIST_INDENT}</w:lvl></w:abstractNum>"
)
# The width of the text between the margins, in twentieths of a point (6.5 inches).
TEXT_WIDTH: Final = 9360


def policy_docx(source: str, title: str) -> bytes:
    """Return a Word document of a policy's Markdown source.

    The title is styled `Title`, `##` headings `Heading1` and deeper ones `Heading2`; list items
    are numbered paragraphs (bullets, or decimals that start again at 1 for each list); tables
    are Word tables with their header row repeated on each page. The parts are stored without
    compression and with a fixed timestamp, so the bytes depend on nothing else.

    Args:
        source: The Markdown.
        title: The document's title property.

    Returns:
        The DOCX file's bytes.
    """
    body, numbered_lists = _docx_body(source_pieces(source))
    document = (
        f'{XML_DECLARATION}<w:document xmlns:w="{WORD_NAMESPACE}"><w:body>{body}'
        "<w:sectPr/></w:body></w:document>"
    )
    core = (
        XML_DECLARATION + "<cp:coreProperties "
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{html.escape(title, quote=False)}</dc:title>"
        f"<dc:creator>{COMPANY_NAME}</dc:creator>"
        "</cp:coreProperties>"
    )
    return zip_archive(
        {
            "[Content_Types].xml": DOCX_CONTENT_TYPES.encode(),
            "_rels/.rels": PACKAGE_RELATIONSHIPS.encode(),
            "word/document.xml": document.encode(),
            "word/_rels/document.xml.rels": DOCUMENT_RELATIONSHIPS.encode(),
            "word/styles.xml": DOCX_STYLES.encode(),
            "word/numbering.xml": _docx_numbering(numbered_lists).encode(),
            "docProps/core.xml": core.encode(),
        }
    )


def _docx_body(pieces: Sequence[Piece]) -> tuple[str, int]:
    """Return the body's XML, and how many numbered lists it has."""
    parts: list[str] = []
    numbered_lists = 0
    previous: PieceKind | None = None
    for piece in pieces:
        match piece.kind:
            case PieceKind.TITLE:
                parts.append(_docx_paragraph(piece.text, style="Title"))
            case PieceKind.HEADING:
                style = f"Heading{min(piece.level - 1, 2)}"
                parts.append(_docx_paragraph(piece.text, style=style))
            case PieceKind.BULLET:
                parts.append(_docx_paragraph(piece.text, list_id=BULLET_LIST))
            case PieceKind.NUMBERED:
                if previous is not PieceKind.NUMBERED:
                    numbered_lists += 1
                parts.append(_docx_paragraph(piece.text, list_id=BULLET_LIST + numbered_lists))
            case PieceKind.TABLE:
                parts.append(_docx_table(piece.rows))
            case PieceKind.PARAGRAPH:
                parts.append(_docx_paragraph(piece.text))
        previous = piece.kind
    return "".join(parts), numbered_lists


def _docx_paragraph(text: str, *, style: str | None = None, list_id: int | None = None) -> str:
    properties = ""
    if list_id is not None:
        style = "ListParagraph"
        properties = f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{list_id}"/></w:numPr>'
    if style is not None:
        properties = f'<w:pStyle w:val="{style}"/>{properties}'
    paragraph_properties = f"<w:pPr>{properties}</w:pPr>" if properties else ""
    return f"<w:p>{paragraph_properties}{_docx_run(text)}</w:p>"


def _docx_run(text: str, *, bold: bool = False) -> str:
    run_properties = "<w:rPr><w:b/></w:rPr>" if bold else ""
    escaped = html.escape(text, quote=False)
    return f'<w:r>{run_properties}<w:t xml:space="preserve">{escaped}</w:t></w:r>'


def _docx_table(rows: Sequence[Sequence[str]]) -> str:
    columns = max(len(row) for row in rows)
    grid = f'<w:gridCol w:w="{TEXT_WIDTH // columns}"/>' * columns
    body = "".join(
        "<w:tr>"
        + ("<w:trPr><w:tblHeader/></w:trPr>" if index == 0 else "")
        + "".join(f"<w:tc><w:p>{_docx_run(cell, bold=index == 0)}</w:p></w:tc>" for cell in row)
        + "</w:tr>"
        for index, row in enumerate(rows)
    )
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/>'
        f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>"
    )


def _docx_numbering(numbered_lists: int) -> str:
    """Return the numbering part: the bullets, and one numbering per list, each from 1."""
    numbered = "".join(
        f'<w:num w:numId="{BULLET_LIST + index}"><w:abstractNumId w:val="1"/>'
        '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
        for index in range(1, numbered_lists + 1)
    )
    return (
        f'{XML_DECLARATION}<w:numbering xmlns:w="{WORD_NAMESPACE}">{DOCX_LIST_KINDS}'
        f'<w:num w:numId="{BULLET_LIST}"><w:abstractNumId w:val="0"/></w:num>{numbered}'
        "</w:numbering>"
    )


# PDF documents

PDF_BODY_SIZE: Final = 10
PDF_HEADING_SIZES: Final = {1: 18, 2: 14}
PDF_SUBHEADING_SIZE: Final = 12
PDF_FOOTER_SIZE: Final = 8
# Characters of a line: a little under what fits the text's width at the body size.
PDF_LINE_WIDTH: Final = 86
# The height of a page's text above its footer, in points, and the footer's baseline: the same
# on every page, as a running footer's is.
PDF_PAGE_HEIGHT: Final = 600
PDF_FOOTER_BASELINE: Final = MARGIN
# Words a wrapped line must not start with: a reader would take the line for a list item.
LIST_MARKER: Final = re.compile(r"\d{1,3}[.)]|[-*]")

type PdfLine = tuple[str, int]
BLANK: Final[PdfLine] = ("", PDF_BODY_SIZE)


@dataclass(frozen=True, slots=True)
class _PdfBlock:
    """A piece's lines, and how the page lays them out.

    Attributes:
        lines: Its lines with their font sizes.
        tight: Whether it follows the block before without a blank line (list items do).
        heading: Whether it stays on the page of the block after it.
    """

    lines: list[PdfLine]
    tight: bool = False
    heading: bool = False


def policy_pdf(source: str, title: str) -> bytes:
    """Return a PDF of a policy's Markdown source, which must be printable ASCII.

    Headings are larger than the body (18 points for the title, 14 for `##` headings, 12 for
    deeper ones; the body is 10); a blank line separates blocks but not list items; lines wrap at
    86 characters, a list item's next lines indented under its text. A block never splits across
    pages and a heading stays with the block after it. Every page ends with a running footer
    naming the policy, the company and the page.

    Args:
        source: The Markdown.
        title: The policy's title, for the footer.

    Returns:
        The PDF's bytes.

    Raises:
        UnicodeEncodeError: If the source or title is not ASCII.
    """
    pages = _pdf_pages(_pdf_blocks(source_pieces(source)))
    texts: list[list[str]] = []
    sizes: list[list[int]] = []
    footer_height = PDF_FOOTER_SIZE + LINE_GAP
    for number, lines in enumerate(pages, start=1):
        space = PAGE_HEIGHT - MARGIN - PDF_FOOTER_BASELINE - footer_height - _height(lines)
        footer = f"{title} | {COMPANY_NAME} | Page {number} of {len(pages)}"
        page = [*lines, *_padding(space), (footer, PDF_FOOTER_SIZE)]
        texts.append([text for text, _ in page])
        sizes.append([size for _, size in page])
    return pdf_document(texts, line_sizes=sizes, title=title)


def _pdf_blocks(pieces: Sequence[Piece]) -> list[_PdfBlock]:
    blocks: list[_PdfBlock] = []
    previous: PieceKind | None = None
    for piece in pieces:
        match piece.kind:
            case PieceKind.TITLE | PieceKind.HEADING:
                size = PDF_HEADING_SIZES.get(piece.level, PDF_SUBHEADING_SIZE)
                blocks.append(_PdfBlock(_sized(_wrapped(piece.text), size), heading=True))
            case PieceKind.BULLET | PieceKind.NUMBERED:
                marker = "- " if piece.kind is PieceKind.BULLET else f"{piece.number}. "
                lines = _wrapped(piece.text, first=marker, rest=" " * len(marker))
                tight = previous in {PieceKind.BULLET, PieceKind.NUMBERED}
                blocks.append(_PdfBlock(_sized(lines, PDF_BODY_SIZE), tight=tight))
            case PieceKind.TABLE:
                rows = [line for row in piece.rows for line in _wrapped(" | ".join(row))]
                blocks.append(_PdfBlock(_sized(rows, PDF_BODY_SIZE)))
            case PieceKind.PARAGRAPH:
                blocks.append(_PdfBlock(_sized(_wrapped(piece.text), PDF_BODY_SIZE)))
        previous = piece.kind
    return blocks


def _pdf_pages(blocks: Sequence[_PdfBlock]) -> list[list[PdfLine]]:
    """Lay the blocks out on pages; a heading and the block after it count as one."""
    units: list[_PdfBlock] = []
    heading: _PdfBlock | None = None
    for block in blocks:
        unit = block
        if heading is not None:
            unit = _PdfBlock([*heading.lines, BLANK, *block.lines], heading.tight, block.heading)
        if unit.heading:
            heading = unit
            continue
        units.append(unit)
        heading = None
    if heading is not None:
        units.append(heading)
    pages: list[list[PdfLine]] = [[]]
    for unit in units:
        lines = unit.lines if unit.tight or not pages[-1] else [BLANK, *unit.lines]
        if pages[-1] and _height(pages[-1]) + _height(lines) > PDF_PAGE_HEIGHT:
            pages.append([])
            lines = unit.lines
        pages[-1].extend(lines)
    return pages


def _wrapped(text: str, *, first: str = "", rest: str = "") -> list[str]:
    """Return text in lines of at most 86 characters, cut between words.

    A line never starts with a word that looks like a list marker (`12.`, `-`): the line before
    takes it, a few characters over.
    """
    lines: list[str] = []
    words: list[str] = []
    prefix = first
    for word in text.split():
        candidate = len(prefix) + len(" ".join(words)) + 1 + len(word)
        if words and candidate > PDF_LINE_WIDTH and not LIST_MARKER.fullmatch(word):
            lines.append(prefix + " ".join(words))
            words, prefix = [], rest
        words.append(word)
    lines.append(prefix + " ".join(words))
    return lines


def _padding(height: int) -> list[PdfLine]:
    """Return blank lines exactly `height` points tall (at least two body lines' worth)."""
    step = PDF_BODY_SIZE + LINE_GAP
    count, rest = divmod(height, step)
    # The last blank line is a little taller, so the lines add up to the height.
    return [BLANK] * (count - 1) + [("", PDF_BODY_SIZE + rest)]


def _sized(lines: Sequence[str], size: int) -> list[PdfLine]:
    return [(line, size) for line in lines]


def _height(lines: Sequence[PdfLine]) -> int:
    return sum(size + LINE_GAP for _, size in lines)


# The rows


@dataclass(frozen=True, slots=True)
class _Person:
    user_id: uuid.UUID
    employee_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _Upload:
    """A version's file, and what parsing it gave."""

    version: SeedVersion
    number: int
    data: bytes
    parsed: ParsedDocument


@dataclass(frozen=True, slots=True)
class _Times:
    """When a version took effect, was uploaded, ingested, published and superseded."""

    effective: date
    uploaded_at: datetime
    started_at: datetime
    finished_at: datetime
    published_at: datetime
    counts: dict[str, int]
    superseded_on: date | None = None

    @property
    def status(self) -> VersionStatus:
        return VersionStatus.PUBLISHED if self.superseded_on is None else VersionStatus.SUPERSEDED

    @property
    def updated_at(self) -> datetime:
        if self.superseded_on is None:
            return self.published_at
        return datetime.combine(self.superseded_on, SUPERSEDED_AT, tzinfo=COMPANY_TZ)

    @property
    def row_version(self) -> int:
        return PUBLISHED_ROW_VERSION if self.superseded_on is None else SUPERSEDED_ROW_VERSION


@dataclass(frozen=True, slots=True)
class _Placed:
    """A seeded document: its policy, id and audience columns."""

    policy: SeedPolicy
    id: uuid.UUID
    audience: dict[str, list[Any]]


class KnowledgeSeed:
    """Writes the policy library for the people in the session's database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
        gateway: The gateway that embeds the passages.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date, gateway: Gateway) -> None:
        self._session = session
        self._anchor = anchor
        self._gateway = gateway
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:knowledge")  # noqa: S311 - reproducible on purpose
        self._ids = IdFactory(
            session_clock(session),
            random.Random(f"{seed}:knowledge:ids"),  # noqa: S311
            "seed",
        )
        self._people: dict[Persona, _Person] = {}
        self._departments: dict[str, uuid.UUID] = {}
        self._cities: dict[str, uuid.UUID] = {}
        self._files: dict[bytes, uuid.UUID] = {}
        self._rows: dict[type[Any], list[dict[str, Any]]] = {}
        self._embedding = True

    async def store(self) -> int:
        """Write the part; return how many passages it wrote."""
        await self._load()
        taken = set(await self._session.scalars(select(DocumentRow.doc_key)))
        policies = [policy for policy in POLICIES if policy.doc_key not in taken]
        uploads = await _read_all(policies)
        await self._load_files([upload.data for group in uploads for upload in group])
        for policy, group in zip(policies, uploads, strict=True):
            await self._policy(policy, group)
        for model in (StoredFileRow, DocumentRow, DocumentVersionRow, DocumentChunkRow):
            rows = self._rows.get(model, [])
            if rows:
                await self._session.execute(insert(model), rows)
        return len(self._rows.get(DocumentChunkRow, []))

    async def _load(self) -> None:
        for persona in (Persona.MEERA, Persona.ROHAN):
            row = (
                await self._session.execute(
                    select(User.id, User.employee_id).where(User.email == PERSONA_EMAILS[persona])
                )
            ).one_or_none()
            if row is None or row.employee_id is None:
                raise LookupError(f"The knowledge part needs {persona.value} in the company.")
            self._people[persona] = _Person(row.id, row.employee_id)
        departments = await self._session.execute(select(Department.code, Department.id))
        self._departments = dict(departments.all())
        cities = await self._session.execute(select(Location.city, Location.id))
        self._cities = dict(cities.all())

    async def _load_files(self, files: Sequence[bytes]) -> None:
        """Note the stored files that already hold some of the bytes: those are shared."""
        digests = [hashlib.sha256(data).digest() for data in files]
        stored = await self._session.execute(
            select(StoredFileRow.sha256, StoredFileRow.id).where(StoredFileRow.sha256.in_(digests))
        )
        self._files = dict(stored.all())

    async def _policy(self, policy: SeedPolicy, uploads: Sequence[_Upload]) -> None:
        meera = self._people[Persona.MEERA]
        audience = self._audience(policy)
        times = [self._times(upload) for upload in uploads]
        in_force = max(
            (index for index, when in enumerate(times) if when.effective <= self._anchor),
            default=0,
        )
        document_id = self._ids.new()
        self._add(
            DocumentRow,
            {
                "id": document_id,
                "doc_key": policy.doc_key,
                "title": policy.title,
                "category": policy.category,
                **audience,
                "listed": True,
                "owner_id": self._people[policy.owner].employee_id,
                "archived_at": None,
                "created_by": meera.user_id,
                "created_at": times[0].uploaded_at,
                "updated_at": times[0].published_at,
                "version": PUBLISHED_ROW_VERSION,
            },
        )
        document = _Placed(policy, document_id, audience)
        for index, (upload, when) in enumerate(zip(uploads, times, strict=True)):
            # The versions before the one in force were superseded on the day it took effect.
            superseded_on = times[in_force].effective if index < in_force else None
            await self._version(document, upload, replace(when, superseded_on=superseded_on))

    async def _version(self, document: _Placed, upload: _Upload, when: _Times) -> None:
        meera = self._people[Persona.MEERA]
        policy, document_id = document.policy, document.id
        parsed = upload.parsed
        chunks = chunk_document(
            parsed, title=policy.title, number=upload.number, effective_from=when.effective
        )
        vectors, model = await self._embed(chunks)
        embedded = sum(vector is not None for vector in vectors)
        version_id = self._ids.new()
        extension = {FileKind.DOCX: "docx", FileKind.PDF: "pdf"}.get(policy.kind, "md")
        filename = f"{policy.doc_key}-v{upload.number}.{extension}"
        counts = {
            "blocks": len(parsed.blocks),
            "chunks": len(chunks),
            "tokens": sum(chunk.token_count for chunk in chunks),
            "embedded": embedded,
            **when.counts,
        }
        self._add(
            DocumentVersionRow,
            {
                "id": version_id,
                "document_id": document_id,
                "number": upload.number,
                "title": policy.title,
                "status": when.status,
                "effective_from": when.effective,
                "file_id": self._file(upload.data, policy.kind, filename, when.uploaded_at),
                "filename": filename,
                "content_type": policy.kind,
                "size_bytes": len(upload.data),
                "pages": parsed.pages,
                "text": parsed.text,
                "blocks": [
                    {
                        "kind": block.kind.value,
                        "level": block.level,
                        "start": block.start,
                        "end": block.end,
                        "page": block.page,
                    }
                    for block in parsed.blocks
                ],
                "ingest_status": IngestStatus.INDEXED,
                "ingest_error": None,
                "ingest_counts": counts,
                "ingest_started_at": when.started_at,
                "ingest_finished_at": when.finished_at,
                "chunk_count": len(chunks),
                "embedded_count": embedded,
                "embedding_model": model if embedded == len(chunks) else None,
                "change_note": upload.version.change_note,
                "uploaded_by": meera.user_id,
                "published_at": when.published_at,
                "published_by": meera.user_id,
                "created_at": when.uploaded_at,
                "updated_at": when.updated_at,
                "version": when.row_version,
            },
        )
        for chunk, vector in zip(chunks, vectors, strict=True):
            self._add(
                DocumentChunkRow,
                _chunk_row(chunk, self._ids.new(), version_id, document_id)
                | document.audience
                | {
                    "embedding": vector,
                    "embedding_model": None if vector is None else model,
                    "published": when.superseded_on is None,
                    "created_at": when.started_at,
                },
            )

    def _times(self, upload: _Upload) -> _Times:
        effective = effective_date(upload.version.effect, self._anchor)
        before_effect = self._rng.randint(*PUBLISHED_BEFORE_EFFECT_DAYS)
        before_anchor = self._rng.randint(*PUBLISHED_BEFORE_ANCHOR_DAYS)
        day = min(
            effective - timedelta(days=before_effect),
            self._anchor - timedelta(days=before_anchor),
        )
        published_at = datetime.combine(day, self._working_time(), tzinfo=COMPANY_TZ)
        uploaded_at = datetime.combine(
            day - timedelta(days=self._rng.randint(*UPLOADED_BEFORE_PUBLISHED_DAYS)),
            self._working_time(),
            tzinfo=COMPANY_TZ,
        )
        started_at = uploaded_at + timedelta(seconds=self._rng.randint(*QUEUE_SECONDS))
        counts = {stage: self._rng.randint(*span) for stage, span in STAGE_MS.items()}
        return _Times(
            effective=effective,
            uploaded_at=uploaded_at,
            started_at=started_at,
            finished_at=started_at + timedelta(milliseconds=sum(counts.values())),
            published_at=published_at,
            counts=counts,
        )

    def _working_time(self) -> time:
        return time(self._rng.randint(*WORKING_HOURS), self._rng.randint(0, 59))

    async def _embed(
        self, chunks: Sequence[PlannedChunk]
    ) -> tuple[list[list[float] | None], str | None]:
        """Embed the passages as ingestion does; after a refusal, nothing more is embedded.

        The calls name no user: the seed's people do not exist outside its transaction yet, and a
        gateway that logs its calls in a database does so in a transaction of its own.
        """
        vectors: list[list[float] | None] = [None] * len(chunks)
        model: str | None = None
        call = CallContext(purpose=Purpose.INGEST, budget_class=BudgetClass.BACKGROUND)
        for start in range(0, len(chunks), EMBED_BATCH_SIZE):
            if not self._embedding:
                break
            batch = chunks[start : start + EMBED_BATCH_SIZE]
            try:
                result = await self._gateway.embed(
                    [chunk.embedding_text for chunk in batch], kind=EmbedKind.DOCUMENT, call=call
                )
            except REFUSALS:
                # The rest wait for `embed_pending`, as an upload's passages would.
                self._embedding = False
                break
            vectors[start : start + len(batch)] = result.vectors
            model = result.model
        return vectors, model

    def _audience(self, policy: SeedPolicy) -> dict[str, list[Any]]:
        departments = [] if policy.department is None else [self._departments[policy.department]]
        locations = [] if policy.city is None else [self._cities[policy.city]]
        return {
            "acl_roles": [role.value for role in policy.roles],
            "acl_departments": departments,
            "acl_locations": locations,
        }

    def _file(self, data: bytes, kind: FileKind, filename: str, uploaded_at: datetime) -> uuid.UUID:
        """The stored file of a version's bytes: identical bytes are stored once."""
        digest = hashlib.sha256(data).digest()
        if digest not in self._files:
            self._files[digest] = self._ids.new()
            self._add(
                StoredFileRow,
                {
                    "id": self._files[digest],
                    "sha256": digest,
                    "content_type": kind,
                    "size_bytes": len(data),
                    "data": data,
                    "filename": filename,
                    "uploaded_by": self._people[Persona.MEERA].user_id,
                    "created_at": uploaded_at,
                },
            )
        return self._files[digest]

    def _add(self, model: type[Any], row: dict[str, Any]) -> None:
        self._rows.setdefault(model, []).append(row)


async def _read_all(policies: Sequence[SeedPolicy]) -> list[list[_Upload]]:
    """Build every version's file and parse it in the child, a few at a time.

    Raises:
        ValueError: If a source does not parse whole, which a test would have caught.
    """
    limit = asyncio.Semaphore(PARSE_CONCURRENCY)
    files = [
        [
            (version, policy_file(policy_source(version.source), policy.kind, policy.title))
            for version in policy.versions
        ]
        for policy in policies
    ]

    async def parse(data: bytes, kind: FileKind) -> ParsedDocument:
        async with limit:
            return await parse_document(data, kind)

    parsed = await asyncio.gather(
        *(
            parse(data, policy.kind)
            for policy, group in zip(policies, files, strict=True)
            for _, data in group
        )
    )
    results = iter(parsed)
    uploads: list[list[_Upload]] = []
    for group in files:
        uploads.append([])
        for number, (version, data) in enumerate(group, start=1):
            result = next(results)
            if result.status is not ParseStatus.PARSED or result.truncated:
                raise ValueError(
                    f"The policy source {version.source} did not parse: {result.error}"
                )
            uploads[-1].append(_Upload(version, number, data, result))
    return uploads


def _chunk_row(
    chunk: PlannedChunk, chunk_id: uuid.UUID, version_id: uuid.UUID, document_id: uuid.UUID
) -> dict[str, Any]:
    return {
        "id": chunk_id,
        "version_id": version_id,
        "document_id": document_id,
        "ordinal": chunk.ordinal,
        "section_path": list(chunk.section_path),
        "page": chunk.page,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "lead_chars": chunk.lead_chars,
        "header": chunk.header,
        "content": chunk.content,
        "token_count": chunk.token_count,
    }


async def store_knowledge(
    session: AsyncSession, *, seed: int, anchor: date, gateway: Gateway
) -> int:
    """Write the policy library.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: The anchor date of the history.
        gateway: The gateway that embeds the passages.

    Returns:
        How many passages were written.
    """
    return await KnowledgeSeed(session, seed=seed, anchor=anchor, gateway=gateway).store()
