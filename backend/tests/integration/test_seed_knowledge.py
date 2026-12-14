"""The knowledge seed part: the policy library of the demo company.

Fifteen policies in Markdown, Word and PDF, with their audiences and versions dated from the
anchor; passages that keep their document's audience and their version's `published`, within the
caps, embedded on the fake provider; files that read back as stored; and a canary in each
restricted policy only.
"""

from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime
from typing import Final

import pytest

from testkit import LogCapture
from testkit.ai import fake_gateway
from testkit.databases import Database, Roles, copy_database, create_database, drop_database
from testkit.databases import fetch_all as rows_of
from testkit.knowledge import inconsistencies
from testkit.rls import persona_principals, sessions_on
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.ledger import DatabaseUsageSink
from verve.ai.text.tokens import count_tokens
from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME
from verve.core.storage import FileKind
from verve.modules.identity.schemas import Persona
from verve.modules.knowledge.parse import parse_document
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, MIN_SIZE
from verve.seed.store import seed_database

ANCHOR: Final = date(2026, 10, 26)
MARKDOWN, DOCX, PDF = FileKind.MARKDOWN.value, FileKind.DOCX.value, FileKind.PDF.value
# doc_key: (title, category, file type, audience: a role, a department code or a city).
LIBRARY: Final = {
    "leave-policy": ("Leave policy", "leave", MARKDOWN, None),
    "attendance-policy": ("Attendance and working hours", "attendance", MARKDOWN, None),
    "remote-work-policy": ("Remote work policy", "remote_work", MARKDOWN, None),
    "travel-expense-policy": ("Travel and expense policy", "travel_expense", DOCX, None),
    "code-of-conduct": ("Code of conduct", "conduct", MARKDOWN, None),
    "posh-policy": ("Prevention of sexual harassment policy", "conduct", MARKDOWN, None),
    "benefits-guide": ("Benefits guide", "benefits", PDF, None),
    "payroll-faq": ("Payroll FAQ", "payroll", MARKDOWN, None),
    "it-security-policy": ("IT and information security policy", "it_security", MARKDOWN, None),
    "holiday-calendar": ("Holiday calendar", "office", MARKDOWN, None),
    "onboarding-guide": ("New joiner guide", "onboarding", MARKDOWN, None),
    "on-call-policy": ("On-call policy", "on_call", MARKDOWN, "ENG"),
    "manager-handbook": ("Manager handbook", "management", MARKDOWN, "manager"),
    "compensation-guidelines": ("Compensation guidelines", "compensation", DOCX, "hr"),
    "pune-office-guide": ("Pune office guide", "office", MARKDOWN, "Pune"),
}
# Each restricted policy's fictional detail, found nowhere else.
CANARIES: Final = {
    "manager-handbook": "LANTERN-HERON-27",
    "compensation-guidelines": "1.137",
    "pune-office-guide": "shuttle leaves Kalyani Nagar at 08:40",
    "on-call-policy": "4471-OC",
}
CHUNK_CAP: Final = 440
HEADER_CAP: Final = 80
CONTENT_CAP: Final = 4000
LIBRARY_ROWS: Final = (
    "SELECT d.doc_key, d.title, d.category, d.listed, d.owner_id, d.created_by, "
    "(SELECT v.content_type FROM app.document_versions v WHERE v.document_id = d.id "
    "ORDER BY v.number LIMIT 1), "
    "coalesce(d.acl_roles[1], (SELECT code FROM app.departments WHERE id = d.acl_departments[1]), "
    "(SELECT city FROM app.locations WHERE id = d.acl_locations[1])), "
    "cardinality(d.acl_roles) + cardinality(d.acl_departments) + cardinality(d.acl_locations) "
    "FROM app.documents d"
)
VERSION_ROWS: Final = (
    "SELECT d.doc_key, v.number, v.status, v.effective_from, v.ingest_status, v.published_at, "
    "v.uploaded_by, v.published_by, v.chunk_count, v.embedded_count, v.embedding_model, "
    "(SELECT count(*) FROM app.document_chunks c WHERE c.version_id = v.id) "
    "FROM app.document_versions v JOIN app.documents d ON d.id = v.document_id "
    "ORDER BY d.doc_key, v.number"
)
# Every moment the part writes.
WRITTEN_AT: Final = (
    "SELECT max(moment) FROM ("
    "SELECT updated_at AS moment FROM app.documents "
    "UNION ALL SELECT updated_at FROM app.document_versions "
    "UNION ALL SELECT ingest_finished_at FROM app.document_versions "
    "UNION ALL SELECT created_at FROM app.document_chunks) moments"
)


def start_of(anchor: date) -> datetime:
    """The moment the seeded day starts, as the frozen clock reads it."""
    return datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)


def statuses(url: str) -> dict[tuple[str, int], tuple[str, date]]:
    """Each version's status and effective date, by document key and number."""
    return {
        (key, number): (status, effective)
        for key, number, status, effective, *_ in rows_of(url, VERSION_ROWS)
    }


@pytest.fixture(scope="module")
def blank(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A migrated database without rows, copied for each anchor."""
    template = create_database(admin_url, roles)
    run_migrations(template.owner_url)
    yield template
    drop_database(admin_url, template.name)


def test_the_library_holds_fifteen_policies_with_their_formats_and_audiences(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    meera, rohan = people[Persona.MEERA], people[Persona.ROHAN]
    rows = rows_of(company.owner_url, LIBRARY_ROWS)

    library = {}
    owners, creators, listed, places = set(), set(), set(), {}
    for key, title, category, shown, owner, creator, kind, audience, count in rows:
        library[key] = (title, category, kind, audience)
        owners.add(owner)
        creators.add(creator)
        listed.add(shown)
        places[key] = count

    assert library == LIBRARY
    assert listed == {True}
    assert owners == {meera.employee_id, rohan.employee_id}
    assert creators == {meera.user_id}
    # A restricted policy is meant for exactly one role, department or office.
    assert places == {key: 0 if audience is None else 1 for key, (*_, audience) in LIBRARY.items()}


def test_versions_take_effect_from_dates_relative_to_the_anchor(company: Database) -> None:
    meera = persona_principals(company.owner_url)[Persona.MEERA].user_id
    rows = rows_of(company.owner_url, VERSION_ROWS)
    published_before = start_of(ANCHOR)
    fake_model = fake_gateway().embedding_model()

    assert statuses(company.owner_url) == {
        ("leave-policy", 1): ("superseded", date(2025, 4, 1)),
        ("leave-policy", 2): ("published", date(2026, 4, 1)),
        ("remote-work-policy", 1): ("published", date(2025, 7, 1)),
        # Scheduled: published, and taking effect on the first day of the next month.
        ("remote-work-policy", 2): ("published", date(2026, 11, 1)),
        ("holiday-calendar", 1): ("published", date(2026, 1, 1)),
    } | {
        (key, 1): ("published", date(2026, 4, 1))
        for key in LIBRARY
        if key not in {"leave-policy", "remote-work-policy", "holiday-calendar"}
    }
    for _, _, _, _, ingest, published_at, uploader, publisher, *counts in rows:
        assert ingest == "indexed"
        assert published_at < published_before
        assert uploader == publisher == meera
        chunks, embedded, model, stored = counts
        assert chunks == embedded == stored > 0
        assert model == fake_model
    assert rows_of(company.owner_url, WRITTEN_AT)[0][0] < published_before


def test_passages_keep_their_documents_audience_and_their_versions_publication(
    company: Database,
) -> None:
    published = dict(
        rows_of(
            company.owner_url,
            "SELECT v.status, array_agg(DISTINCT c.published) "
            "FROM app.document_chunks c JOIN app.document_versions v ON v.id = c.version_id "
            "GROUP BY v.status",
        )
    )

    assert inconsistencies(company.owner_url) == {}
    assert published == {"published": [True], "superseded": [False]}


def test_every_passage_fits_the_caps_and_points_into_its_versions_text(
    company: Database,
) -> None:
    rows = rows_of(
        company.owner_url,
        "SELECT c.header, c.content, c.token_count, c.char_start, c.char_end, c.lead_chars, "
        "v.text FROM app.document_chunks c JOIN app.document_versions v ON v.id = c.version_id",
    )

    assert len(rows) > len(LIBRARY) * 5
    for header, content, tokens, start, end, lead, text in rows:
        assert count_tokens(f"{header}\n\n{content}") <= CHUNK_CAP
        assert tokens <= CHUNK_CAP
        assert count_tokens(header) <= HEADER_CAP
        assert 0 < len(content) <= CONTENT_CAP
        assert content[lead:] == text[start:end]


async def test_each_file_reads_back_as_its_version_stores_it(company: Database) -> None:
    rows = rows_of(
        company.owner_url,
        "SELECT d.doc_key, f.data, v.content_type, v.text, v.blocks, v.pages "
        "FROM app.document_versions v JOIN app.files f ON f.id = v.file_id "
        "JOIN app.documents d ON d.id = v.document_id",
    )

    assert len(rows) == len(LIBRARY) + 2
    for key, data, kind, text, blocks, pages in rows:
        parsed = await parse_document(bytes(data), FileKind(kind))
        read = [
            {"kind": b.kind.value, "level": b.level, "start": b.start, "end": b.end, "page": b.page}
            for b in parsed.blocks
        ]
        assert (parsed.text, read, parsed.pages) == (text, blocks, pages), key


def test_the_word_and_pdf_policies_keep_their_headings_lists_and_tables(company: Database) -> None:
    rows = rows_of(
        company.owner_url,
        "SELECT d.doc_key, v.pages, v.text, v.blocks FROM app.document_versions v "
        "JOIN app.documents d ON d.id = v.document_id WHERE v.content_type <> 'text/markdown'",
    )
    kinds = {key: Counter(block["kind"] for block in blocks) for key, _, _, blocks in rows}
    levels = {
        key: {block["level"] for block in blocks if block["kind"] == "heading"}
        for key, _, _, blocks in rows
    }
    benefits_pages, benefits_text = next((p, t) for key, p, t, _ in rows if key == "benefits-guide")

    assert {key: set(counted) for key, counted in kinds.items()} == {
        "travel-expense-policy": {"heading", "paragraph", "list_item", "table"},
        "compensation-guidelines": {"heading", "paragraph", "list_item", "table"},
        "benefits-guide": {"heading", "paragraph", "list_item"},
    }
    assert levels["benefits-guide"] == {1, 2}
    # The running footer is on every page, and in no passage.
    assert benefits_pages >= 3
    assert "Page 1 of" not in benefits_text
    assert benefits_text.startswith("SYNTHETIC POLICY.")


def test_each_canary_is_in_its_restricted_policy_only(company: Database) -> None:
    for key, canary in CANARIES.items():
        found = rows_of(
            company.owner_url,
            "SELECT DISTINCT d.doc_key FROM app.document_chunks c "
            "JOIN app.documents d ON d.id = c.document_id WHERE strpos(c.content, %s) > 0",
            (canary,),
        )
        assert found == [(key,)], canary


def test_the_part_writes_rows_only(company: Database) -> None:
    events = rows_of(
        company.owner_url,
        "SELECT count(*) FROM app.domain_events WHERE starts_with(topic, 'document.')",
    )
    audited = rows_of(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE starts_with(entity_type, 'document')",
    )

    assert events == audited == [(0,)]


@pytest.mark.parametrize(
    ("anchor", "year_start", "next_month"),
    [
        (date(2027, 3, 31), date(2026, 4, 1), date(2027, 4, 1)),
        (date(2027, 4, 1), date(2027, 4, 1), date(2027, 5, 1)),
    ],
    ids=["the-last-day-of-a-financial-year", "the-first-day-of-the-next"],
)
async def test_the_versions_follow_the_financial_year_of_any_anchor(
    anchor: date,
    year_start: date,
    next_month: date,
    admin_url: str,
    roles: Roles,
    blank: Database,
) -> None:
    database = copy_database(admin_url, roles, blank.name)
    try:
        await seed_database(
            database.owner_url,
            seed=DEFAULT_SEED,
            size=MIN_SIZE,
            anchor=anchor,
            gateway=fake_gateway(),
        )
        url = database.owner_url
        found = statuses(url)

        assert found[("leave-policy", 1)] == (
            "superseded",
            year_start.replace(year=year_start.year - 1),
        )
        assert found[("leave-policy", 2)] == ("published", year_start)
        assert found[("remote-work-policy", 1)] == ("published", date(2026, 7, 1))
        assert found[("remote-work-policy", 2)] == ("published", next_month)
        assert found[("holiday-calendar", 1)] == ("published", date(2027, 1, 1))
        assert found[("payroll-faq", 1)] == ("published", year_start)
        assert inconsistencies(url) == {}
        assert rows_of(url, WRITTEN_AT)[0][0] < start_of(anchor)
    finally:
        drop_database(admin_url, database.name)


async def test_a_gateway_that_logs_to_the_database_logs_the_seeds_calls(
    admin_url: str, roles: Roles, blank: Database, logs: LogCapture
) -> None:
    # The seed's people exist only inside its transaction, and the ledger writes in a transaction
    # of its own, so the seed's calls name no person.
    database = copy_database(admin_url, roles, blank.name)
    try:
        async with sessions_on(database.app_url) as sessions:
            gateway = Gateway.fake(sink=DatabaseUsageSink(sessions))
            await seed_database(
                database.owner_url, seed=DEFAULT_SEED, size=MIN_SIZE, anchor=ANCHOR, gateway=gateway
            )
            await gateway.aclose()
        calls = rows_of(
            database.owner_url,
            "SELECT operation, purpose, budget_class, user_id IS NULL, count(*) "
            "FROM ai.llm_calls GROUP BY 1, 2, 3, 4",
        )
        versions = rows_of(database.owner_url, "SELECT count(*) FROM app.document_versions")

        assert calls == [("embed", "ingest", "background", True, versions[0][0])]
        assert logs.events("llm_ledger_write_failed") == []
    finally:
        drop_database(admin_url, database.name)
