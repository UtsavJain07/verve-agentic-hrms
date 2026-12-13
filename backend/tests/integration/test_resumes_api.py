"""An application's resume through the API: upload, replace, read and download.

Each test adds its own applications, as the schema owner, to the seeded company's open jobs:
Senior Backend Engineer, which Arjun hires for, and Product Designer, which another manager does.
Meera (HR) uploads; Arjun reads the resumes of Arjun's job; Priya reads a resume once Priya sits
on one of the application's interviews.
"""

import hashlib
import uuid
from collections.abc import Callable
from typing import Any, Final
from urllib.parse import quote

import httpx
import psycopg
import pytest

from testkit import files
from testkit.databases import Database, fetch_all
from testkit.recruiting import add_application, add_candidate, add_interview
from testkit.talent import one
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.modules.files.limits import MIB, RESUME_MAX_BYTES
from verve.modules.identity.schemas import Persona

APPLICATIONS: Final = "/api/v1/recruiting/applications"
PDF: Final = "application/pdf"
DOCX: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
E_ACUTE: Final = chr(0xE9)

type Headers = Callable[[Persona], dict[str, str]]


def application_to(company: Database, title: str, first_name: str = "Tara") -> uuid.UUID:
    """Add an application at `applied` to the open job with `title`; return its id."""
    job = one(
        company.owner_url,
        "SELECT id FROM app.requisitions WHERE title = %s AND status = 'open'",
        (title,),
    )
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        candidate = add_candidate(conn, first_name, "Quill")
        return add_application(conn, requisition_id=job, candidate_id=candidate)


async def upload(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    application: uuid.UUID,
    data: bytes,
    name: str = "Tara_Quill_Resume.pdf",
    if_match: str | None = None,
) -> httpx.Response:
    precondition = {} if if_match is None else {"If-Match": if_match}
    return await api.put(
        f"{APPLICATIONS}/{application}/resume",
        files={"resume": (name, data, "application/octet-stream")},
        headers=headers | precondition,
    )


def problem(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["type"].rpartition(":")[2]


def resume_row(company: Database, application: uuid.UUID) -> tuple[Any, ...]:
    ((*row,),) = fetch_all(
        company.owner_url,
        "SELECT r.filename, r.content_type, r.size_bytes, r.parse_status, r.version, "
        "r.uploaded_by, f.sha256 FROM app.resumes r JOIN app.files f ON f.id = r.file_id "
        "WHERE r.application_id = %s",
        (application,),
    )
    return tuple(row)


def events_of(company: Database, resume: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        company.owner_url,
        "SELECT payload FROM app.domain_events WHERE topic = 'resume.uploaded' "
        "AND aggregate_id = %s ORDER BY occurred_at, id",
        (resume,),
    )


@pytest.fixture
def meera(as_: Headers) -> dict[str, str]:
    return as_(Persona.MEERA)


async def test_hr_uploads_a_resume_whose_text_is_read_later(
    api: httpx.AsyncClient,
    company: Database,
    meera: dict[str, str],
    people: dict[Persona, Principal],
) -> None:
    application = application_to(company, "Senior Backend Engineer")
    data = files.text_pdf("Tara Quill", "Backend Engineer")

    response = await upload(api, meera, application, data)
    body = response.json()
    read = await api.get(f"{APPLICATIONS}/{application}/resume", headers=meera)
    audits = fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id, entity_id FROM audit.audit_log "
        "WHERE action LIKE 'resume.%%'",
    )

    assert response.status_code == 202
    assert response.headers["ETag"] == '"1"'
    assert (body["filename"], body["content_type"], body["size_bytes"]) == (
        "Tara_Quill_Resume.pdf",
        PDF,
        len(data),
    )
    assert (body["parse_status"], body["text"], body["pages"], body["version"]) == (
        "pending",
        None,
        None,
        1,
    )
    assert body["uploaded_by"]["name"] == "Meera Iyer"
    assert read.status_code == 200
    assert read.json() == body
    assert read.headers["ETag"] == '"1"'
    assert resume_row(company, application)[3:] == (
        "pending",
        1,
        people[Persona.MEERA].user_id,
        hashlib.sha256(data).digest(),
    )
    assert events_of(company, body["id"]) == [({"resume_id": body["id"], "version": 1},)]
    assert audits == [("resume.uploaded", people[Persona.MEERA].user_id, uuid.UUID(body["id"]))]


async def test_a_replacement_needs_the_resumes_etag(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")
    first = await upload(api, meera, application, files.text_pdf("First"))
    resume = first.json()["id"]

    without = await upload(api, meera, application, files.text_docx("Second"), "second.docx")
    stale = await upload(api, meera, application, files.text_docx("Second"), "second.docx", '"7"')
    replaced = await upload(
        api, meera, application, files.text_docx("Second"), "second.docx", '"1"'
    )
    actions = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
        (resume,),
    )

    assert problem(without) == (428, "precondition-required")
    assert problem(stale) == (412, "precondition-failed")
    assert replaced.status_code == 202
    assert replaced.headers["ETag"] == '"2"'
    assert (replaced.json()["id"], replaced.json()["version"]) == (resume, 2)
    assert resume_row(company, application)[:5] == (
        "second.docx",
        DOCX,
        len(files.text_docx("Second")),
        "pending",
        2,
    )
    assert events_of(company, resume) == [
        ({"resume_id": resume, "version": 1},),
        ({"resume_id": resume, "version": 2},),
    ]
    assert actions == [("resume.uploaded",), ("resume.replaced",)]


async def test_an_etag_for_an_application_without_a_resume_is_stale(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")

    response = await upload(api, meera, application, files.text_pdf("New"), if_match='"1"')

    assert problem(response) == (412, "precondition-failed")


async def test_the_type_comes_from_the_content_not_the_name(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")

    response = await upload(api, meera, application, files.text_pdf("A PDF"), "resume.docx")

    assert response.status_code == 202
    assert (response.json()["filename"], response.json()["content_type"]) == ("resume.pdf", PDF)


@pytest.mark.parametrize(
    ("data", "name", "status", "slug"),
    [
        (files.html_page(), "resume.pdf", 415, "unsupported-file-type"),
        (files.elf_executable(), "resume.pdf", 415, "unsupported-file-type"),
        (files.macro_docx(), "resume.docm", 415, "unsupported-file-type"),
        (files.plain_zip(), "resume.docx", 415, "unsupported-file-type"),
        (files.ole_document(), "resume.doc", 415, "unsupported-file-type"),
        (files.zip_bomb_docx(), "resume.docx", 415, "unsupported-file-type"),
        (b"", "resume.pdf", 422, "empty-file"),
        (bytes(RESUME_MAX_BYTES + 1), "resume.pdf", 413, "file-too-large"),
    ],
    ids=["html", "executable", "macros", "plain-zip", "ole", "zip-bomb", "empty", "too-large"],
)
async def test_a_file_that_is_no_resume_is_refused(
    api: httpx.AsyncClient,
    company: Database,
    meera: dict[str, str],
    data: bytes,
    name: str,
    status: int,
    slug: str,
) -> None:
    application = application_to(company, "Senior Backend Engineer")

    response = await upload(api, meera, application, data, name)

    assert problem(response) == (status, slug)
    assert (
        one(
            company.owner_url,
            "SELECT count(*) FROM app.resumes WHERE application_id = %s",
            (application,),
        )
        == 0
    )


async def test_a_resume_of_exactly_5_mib_is_taken(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")
    pdf = files.text_pdf("Padded")
    # A comment after the header pads the file to the limit; it still reads as a PDF.
    padding = RESUME_MAX_BYTES - len(pdf) - 2
    data = pdf[:9] + b"%" + b"x" * padding + b"\n" + pdf[9:]

    response = await upload(api, meera, application, data)

    assert len(data) == RESUME_MAX_BYTES
    assert response.status_code == 202
    assert response.json()["size_bytes"] == RESUME_MAX_BYTES


async def test_a_body_over_the_routes_limit_is_refused_before_it_is_read(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")

    response = await upload(api, meera, application, bytes(7 * MIB))

    assert problem(response) == (413, "payload-too-large")


async def test_identical_bytes_are_stored_once_under_each_resumes_own_name(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    data = files.text_pdf("Shared bytes")
    first = application_to(company, "Senior Backend Engineer", "Tara")
    second = application_to(company, "Product Designer", "Uma")

    responses = [
        await upload(api, meera, first, data, "first.pdf"),
        await upload(api, meera, second, data, "second.pdf"),
    ]
    stored = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.files WHERE sha256 = %s",
        (hashlib.sha256(data).digest(),),
    )
    names = {resume_row(company, application)[0] for application in (first, second)}

    assert [response.status_code for response in responses] == [202, 202]
    assert stored == [(1,)]
    assert names == {"first.pdf", "second.pdf"}


async def test_a_download_is_an_attachment_with_the_safe_headers(
    api: httpx.AsyncClient, company: Database, meera: dict[str, str]
) -> None:
    application = application_to(company, "Senior Backend Engineer")
    data = files.text_pdf("Download me")
    name = f"R{E_ACUTE}sum{E_ACUTE} Tara.pdf"
    await upload(api, meera, application, data, name)

    response = await api.get(f"{APPLICATIONS}/{application}/resume/file", headers=meera)

    assert response.status_code == 200
    assert response.content == data
    assert response.headers["Content-Type"] == PDF
    assert response.headers["Content-Disposition"] == (
        f"attachment; filename=\"Resume Tara.pdf\"; filename*=UTF-8''{quote(name, safe='')}"
    )
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"


async def test_whoever_sees_the_application_reads_its_resume_and_only_hr_uploads(
    api: httpx.AsyncClient,
    as_: Headers,
    company: Database,
    meera: dict[str, str],
    people: dict[Persona, Principal],
) -> None:
    mine = application_to(company, "Senior Backend Engineer", "Tara")
    theirs = application_to(company, "Product Designer", "Uma")
    for application in (mine, theirs):
        await upload(api, meera, application, files.text_pdf("Readable"))
    arjun, priya, kabir = (
        as_(persona) for persona in (Persona.ARJUN, Persona.PRIYA, Persona.KABIR)
    )
    audit_rows = one(company.owner_url, "SELECT count(*) FROM audit.audit_log")

    reads = {
        "arjun, own job": await api.get(f"{APPLICATIONS}/{mine}/resume", headers=arjun),
        "arjun, job b": await api.get(f"{APPLICATIONS}/{theirs}/resume", headers=arjun),
        "priya without a seat": await api.get(f"{APPLICATIONS}/{mine}/resume", headers=priya),
        "an unknown application": await api.get(
            f"{APPLICATIONS}/{uuid.uuid4()}/resume", headers=meera
        ),
    }
    priya_employee = people[Persona.PRIYA].employee_id
    assert priya_employee is not None
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        add_interview(
            conn,
            application_id=mine,
            panel=[priya_employee],
            scheduled_by=people[Persona.MEERA].user_id,
        )
    seated = await api.get(f"{APPLICATIONS}/{mine}/resume/file", headers=priya)
    uploads = {
        "arjun": await upload(api, arjun, mine, files.text_pdf("Arjun's"), if_match='"1"'),
        "kabir": await upload(api, kabir, mine, files.text_pdf("Kabir's"), if_match='"1"'),
        "meera, unknown": await upload(api, meera, uuid.uuid4(), files.text_pdf("Nobody's")),
    }

    assert {who: response.status_code for who, response in reads.items()} == {
        "arjun, own job": 200,
        "arjun, job b": 404,
        "priya without a seat": 404,
        "an unknown application": 404,
    }
    assert seated.status_code == 200
    assert {who: response.status_code for who, response in uploads.items()} == {
        "arjun": 403,
        "kabir": 202,
        "meera, unknown": 404,
    }
    # Reading a resume is not audited: only Kabir's replacement was.
    assert one(company.owner_url, "SELECT count(*) FROM audit.audit_log") == audit_rows + 1
