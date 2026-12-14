"""The Postgres file store: identical bytes once, reads by id, and the nightly prune of orphans.

Saving and reading work as the system whoever calls them, so these tests call them for Meera
(HR), who may not touch `app.files` directly; the prune runs as the nightly job does, in a system
context. Each test works on a copy of the seeded company.
"""

import asyncio
import hashlib
import uuid
from datetime import date, datetime, timedelta
from typing import Final

import pytest

from testkit import files
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals, sessions_on, user_context
from testkit.talent import one
from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME, FrozenClock
from verve.core.context import RequestContext, system_context
from verve.core.db import transaction
from verve.core.errors import NotFound
from verve.core.storage import CheckedUpload, FileKind
from verve.modules.files.storage import PostgresStorage, get_storage
from verve.modules.identity.schemas import Persona

ANCHOR: Final = date(2026, 10, 26)
# The frozen clock stamps new files at the start of the anchor's day.
STORED_AT: Final = datetime.combine(ANCHOR, FROZEN_START_TIME, tzinfo=COMPANY_TZ)


def upload(data: bytes, kind: FileKind = FileKind.PDF, name: str = "resume.pdf") -> CheckedUpload:
    return CheckedUpload(kind=kind, data=data, sha256=hashlib.sha256(data).digest(), filename=name)


def file_rows(company: Database, data: bytes) -> list[tuple[object, ...]]:
    return fetch_all(
        company.owner_url,
        "SELECT id, content_type, size_bytes, filename FROM app.files WHERE sha256 = %s",
        (hashlib.sha256(data).digest(),),
    )


@pytest.fixture
def meera(company: Database) -> RequestContext:
    return user_context(persona_principals(company.owner_url)[Persona.MEERA])


async def test_identical_bytes_are_stored_once(company: Database, meera: RequestContext) -> None:
    data = files.text_pdf("Stored once.")
    store = PostgresStorage()
    async with sessions_on(company.app_url) as sessions:
        async with transaction(sessions, meera) as session:
            first = await store.save(session, upload(data), uploaded_by=None)
        async with transaction(sessions, meera) as session:
            # The same bytes under another name and kind claimed: the stored file wins.
            again = await store.save(
                session, upload(data, FileKind.DOCX, "copy.docx"), uploaded_by=None
            )

    assert again == first
    assert first.kind is FileKind.PDF
    assert file_rows(company, data) == [(first.id, "application/pdf", len(data), "resume.pdf")]


async def test_other_bytes_are_another_file(company: Database, meera: RequestContext) -> None:
    store = PostgresStorage()
    async with sessions_on(company.app_url) as sessions, transaction(sessions, meera) as session:
        one_file = await store.save(session, upload(files.text_pdf("One")), uploaded_by=None)
        other = await store.save(session, upload(files.text_pdf("Other")), uploaded_by=None)

    assert one_file.id != other.id


async def test_two_saves_of_the_same_bytes_at_once_share_one_file(
    company: Database, meera: RequestContext
) -> None:
    data = files.text_docx("Saved twice at once.")
    store = PostgresStorage()

    async def save() -> uuid.UUID:
        async with transaction(sessions, meera) as session:
            stored = await store.save(session, upload(data, FileKind.DOCX), uploaded_by=None)
            # Both inserts are in flight before either commits.
            await asyncio.sleep(0.2)
            return stored.id

    async with sessions_on(company.app_url) as sessions:
        ids = await asyncio.gather(save(), save())

    assert ids[0] == ids[1]
    assert len(file_rows(company, data)) == 1


async def test_a_file_is_read_by_its_id(company: Database, meera: RequestContext) -> None:
    data = files.text_pdf("Read me.")
    store = get_storage()
    async with sessions_on(company.app_url) as sessions, transaction(sessions, meera) as session:
        stored = await store.save(session, upload(data), uploaded_by=None)
        read = await store.read(session, stored.id)

    assert read == data


async def test_reading_a_missing_file_is_not_found(
    company: Database, meera: RequestContext
) -> None:
    async with sessions_on(company.app_url) as sessions, transaction(sessions, meera) as session:
        with pytest.raises(NotFound):
            await PostgresStorage().read(session, uuid.uuid4())


async def test_the_prune_deletes_old_files_no_record_points_to(
    company: Database, meera: RequestContext
) -> None:
    old, recent = files.text_pdf("An old orphan."), files.text_pdf("A recent orphan.")
    store = PostgresStorage()
    referenced = one(
        company.owner_url,
        "SELECT count(*) FROM app.files f WHERE EXISTS (SELECT 1 FROM app.resumes r "
        "WHERE r.file_id = f.id) OR EXISTS (SELECT 1 FROM app.document_versions v "
        "WHERE v.file_id = f.id)",
    )
    three_days_ago = FrozenClock(ANCHOR - timedelta(days=3))
    async with (
        sessions_on(company.app_url, three_days_ago) as sessions,
        transaction(sessions, meera) as session,
    ):
        await store.save(session, upload(old), uploaded_by=None)
    async with sessions_on(company.app_url) as sessions:
        async with transaction(sessions, meera) as session:
            await store.save(session, upload(recent), uploaded_by=None)
        async with transaction(sessions, system_context("prune")) as session:
            pruned = await store.prune_orphans(session, before=STORED_AT - timedelta(days=1))

    assert pruned == 1
    assert file_rows(company, old) == []
    assert len(file_rows(company, recent)) == 1
    assert one(company.owner_url, "SELECT count(*) FROM app.files") == referenced + 1


async def test_the_prune_keeps_every_file_a_resume_points_to(company: Database) -> None:
    before = one(company.owner_url, "SELECT count(*) FROM app.files")
    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("prune")) as session,
    ):
        pruned = await PostgresStorage().prune_orphans(
            session, before=STORED_AT + timedelta(days=1)
        )

    assert pruned == 0
    assert one(company.owner_url, "SELECT count(*) FROM app.files") == before
