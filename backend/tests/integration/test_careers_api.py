"""The public careers pages through the API, signed out: the open jobs, a job's page and applying.

Each test runs the API on a copy of the seeded company with the web app's signing key set, so a
request can come from any visitor's IP address, as the web app's server signs it. The limits
count in memory, from zero for each test.
"""

import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker
from testkit import files as documents
from testkit.databases import Database, fetch_all
from testkit.recruiting import add_application, add_candidate
from testkit.talent import one
from verve.core.clock import COMPANY_TZ
from verve.core.config import AppProfile
from verve.core.db import libpq_url
from verve.core.security import sign_client_ip
from verve.main import create_app
from verve.modules.files.limits import MIB, RESUME_MAX_BYTES

CAREERS: Final = "/api/v1/careers"
JOB_FIELDS: Final = {
    "id",
    "title",
    "department",
    "location",
    "employment_type",
    "posted_on",
    "summary",
}
PAGE_FIELDS: Final = JOB_FIELDS | {"description_md", "company", "sandbox"}
RECEIVED: Final = {"received": True}
VISITOR: Final = "198.51.100.20"
STORED: Final = (
    "SELECT (SELECT count(*) FROM app.candidates), (SELECT count(*) FROM app.applications), "
    "(SELECT count(*) FROM app.resumes), (SELECT count(*) FROM app.files)"
)


class Careers:
    """The API on a copy of the company, and how a visitor reaches it.

    Args:
        app: The API.
        client: An HTTP client calling it in process.
        key: The key the web app's server signs client addresses with.
    """

    def __init__(self, app: FastAPI, client: httpx.AsyncClient, key: str) -> None:
        self.app = app
        self.client = client
        self._key = key

    def visitor(self, ip: str = VISITOR) -> dict[str, str]:
        """Headers that make a request come from `ip`, as the web app forwards it."""
        signature = sign_client_ip(ip, secret=self._key, at=self.app.state.clock.now())
        return {"X-Verve-Client-IP": ip, "X-Verve-Client-IP-Signature": signature}

    async def apply(
        self,
        job_id: object,
        *,
        ip: str = VISITOR,
        resume: tuple[str, bytes] | None = None,
        **fields: str,
    ) -> httpx.Response:
        """Send the careers form for a job, with a one-page PDF unless told otherwise."""
        name, data = resume or ("Asha_Rao_Resume.pdf", documents.text_pdf("Asha Rao", "Engineer"))
        return await self.client.post(
            f"{CAREERS}/apply",
            data=form(job_id) | fields,
            files={"resume": (name, data, "application/octet-stream")},
            headers=self.visitor(ip),
        )


def form(job_id: object) -> dict[str, str]:
    """A complete careers form for a job."""
    return {
        "job_id": str(job_id),
        "first_name": "Asha",
        "last_name": "Rao",
        "email": "asha.rao@example.com",
        "location": "Pune",
        "cover_note": "I would love to help build what comes next.",
        "consent": "true",
        "website": "",
    }


def stored(company: Database) -> tuple[Any, ...]:
    """How many candidates, applications, resumes, files and events there are."""
    ((*counts,),) = fetch_all(company.owner_url, STORED)
    return (*counts, one(company.owner_url, "SELECT count(*) FROM app.domain_events"))


def jobs(company: Database, status: str = "open") -> list[uuid.UUID]:
    """The seeded jobs in `status`, newest first."""
    return [
        job_id
        for (job_id,) in fetch_all(
            company.owner_url,
            "SELECT id FROM app.requisitions WHERE status = %s ORDER BY opened_at DESC, id",
            (status,),
        )
    ]


def job(company: Database, status: str = "open", title: str | None = None) -> uuid.UUID:
    """A seeded job in `status`, the given one or the newest."""
    if title is None:
        return jobs(company, status)[0]
    found: uuid.UUID = one(
        company.owner_url,
        "SELECT id FROM app.requisitions WHERE status = %s AND title = %s",
        (status, title),
    )
    return found


@pytest.fixture
async def careers(
    make_settings: SettingsMaker,
    company: Database,
    anchor: date,
    run_app: AppRunner,
    logs: LogCapture,
) -> AsyncIterator[Careers]:
    """The API with a signing key for client addresses, its lifespan running."""
    key = secrets.token_urlsafe(48)
    settings = make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        bff_shared_secret=key,
    )
    app = create_app(settings)
    logs.start()
    async with run_app(app) as client:
        yield Careers(app, client, key)


async def test_the_open_jobs_are_listed_signed_out_newest_first(
    careers: Careers, company: Database
) -> None:
    response = await careers.client.get(f"{CAREERS}/jobs")
    body = response.json()
    open_jobs = fetch_all(
        company.owner_url,
        "SELECT r.id, r.title, d.name, l.name, r.employment_type, r.opened_at "
        "FROM app.requisitions r JOIN app.departments d ON d.id = r.department_id "
        "JOIN app.locations l ON l.id = r.location_id WHERE r.status = 'open' "
        "ORDER BY r.opened_at DESC, r.id DESC",
    )

    assert response.status_code == 200
    assert set(body) == {"company", "sandbox", "jobs"}
    assert (body["company"], body["sandbox"]) == ("Azulejo Labs", True)
    assert [set(item) for item in body["jobs"]] == [JOB_FIELDS] * len(open_jobs)
    assert [
        (item["id"], item["title"], item["department"], item["location"]) for item in body["jobs"]
    ] == [(str(row[0]), row[1], row[2], row[3]) for row in open_jobs]
    assert [item["posted_on"] for item in body["jobs"]] == [
        row[5].astimezone(COMPANY_TZ).date().isoformat() for row in open_jobs
    ]
    assert all(0 < len(item["summary"]) <= 200 for item in body["jobs"])


async def test_a_jobs_page_shows_its_description_and_nothing_internal(
    careers: Careers, company: Database
) -> None:
    backend = job(company, title="Senior Backend Engineer")
    description = one(
        company.owner_url, "SELECT description_md FROM app.requisitions WHERE id = %s", (backend,)
    )

    response = await careers.client.get(f"{CAREERS}/jobs/{backend}")
    body = response.json()

    assert response.status_code == 200
    assert set(body) == PAGE_FIELDS
    assert body["description_md"] == description
    assert body["summary"] == description.split("\n\n", 1)[0]
    assert (body["department"], body["employment_type"]) == ("Engineering", "full_time")
    assert (body["company"], body["sandbox"]) == ("Azulejo Labs", True)
    assert "Arjun" not in response.text


@pytest.mark.parametrize("status", ["draft", "pending_approval", "on_hold", "closed"])
async def test_a_job_that_is_not_open_is_not_found(
    careers: Careers, company: Database, status: str
) -> None:
    page = await careers.client.get(f"{CAREERS}/jobs/{job(company, status)}")
    before = stored(company)
    applied = await careers.apply(job(company, status))

    assert page.status_code == 404
    assert page.json()["type"] == "urn:verve:problem:not-found"
    assert applied.status_code == 404
    assert stored(company) == before


async def test_an_unknown_job_is_not_found(careers: Careers) -> None:
    response = await careers.client.get(f"{CAREERS}/jobs/{uuid.uuid4()}")

    assert response.status_code == 404


async def test_the_sandbox_refuses_an_address_that_reaches_a_real_person(
    careers: Careers, company: Database
) -> None:
    before = stored(company)

    response = await careers.apply(job(company), email="asha.rao@mail.invalid")

    assert response.status_code == 422
    assert response.json()["type"] == "urn:verve:problem:sandbox-email"
    assert [error["pointer"] for error in response.json()["errors"]] == ["/body/email"]
    assert stored(company) == before


async def test_fields_that_do_not_pass_are_named_together(
    careers: Careers, company: Database
) -> None:
    before = stored(company)

    response = await careers.apply(
        "not-a-job", first_name="", email="nobody", consent="false", cover_note="x" * 2001
    )

    assert response.status_code == 422
    assert [error["pointer"] for error in response.json()["errors"]] == [
        "/body/job_id",
        "/body/first_name",
        "/body/email",
        "/body/cover_note",
        "/body/consent",
    ]
    assert stored(company) == before


@pytest.mark.parametrize(
    ("resume", "status", "problem"),
    [
        (("resume.pdf", documents.html_page()), 415, "unsupported-file-type"),
        (("resume.docx", documents.macro_docx()), 415, "unsupported-file-type"),
        (("resume.pdf", b""), 422, "empty-file"),
        (("resume.pdf", bytes(RESUME_MAX_BYTES + 1)), 413, "file-too-large"),
    ],
    ids=["html", "macros", "empty", "too-large"],
)
async def test_a_resume_that_does_not_pass_is_refused(
    careers: Careers, company: Database, resume: tuple[str, bytes], status: int, problem: str
) -> None:
    before = stored(company)

    response = await careers.apply(job(company), resume=resume)

    assert response.status_code == status
    assert response.json()["type"] == f"urn:verve:problem:{problem}"
    assert stored(company) == before


async def test_a_body_over_the_routes_limit_is_refused_before_it_is_read(
    careers: Careers, company: Database
) -> None:
    response = await careers.apply(job(company), resume=("resume.pdf", bytes(7 * MIB)))

    assert response.status_code == 413
    assert response.json()["type"] == "urn:verve:problem:payload-too-large"


async def test_a_filled_honeypot_is_answered_as_an_application_and_keeps_nothing(
    careers: Careers, company: Database, logs: LogCapture
) -> None:
    before = stored(company)

    response = await careers.apply(
        job(company), website="https://offers.example.net", email="bot@example.org"
    )

    assert response.status_code == 202
    assert response.json() == RECEIVED
    assert stored(company) == before
    assert len(logs.events("careers_honeypot")) == 1
    assert "bot@example.org" not in logs.text
    assert "offers.example.net" not in logs.text


async def test_a_repeat_of_an_address_for_a_job_is_answered_and_keeps_nothing(
    careers: Careers, company: Database
) -> None:
    backend = job(company, title="Senior Backend Engineer")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        candidate = add_candidate(conn, "Asha", "Rao")
        add_application(conn, requisition_id=backend, candidate_id=candidate)
    before = stored(company)

    response = await careers.apply(backend, email="Asha.Rao@Example.com")

    assert response.status_code == 202
    assert response.json() == RECEIVED
    assert stored(company) == before


async def test_one_client_ip_sends_ten_applications_in_ten_minutes(
    careers: Careers, company: Database
) -> None:
    sent = [
        await careers.apply(job(company), website="filled", email=f"visitor{n}@example.com")
        for n in range(11)
    ]
    elsewhere = await careers.apply(job(company), ip="198.51.100.21", website="filled")

    assert [response.status_code for response in sent] == [202] * 10 + [429]
    assert sent[-1].json()["type"] == "urn:verve:problem:rate-limited"
    assert int(sent[-1].headers["Retry-After"]) > 0
    assert elsewhere.status_code == 202


async def test_one_jobs_form_takes_thirty_applications_in_ten_minutes(
    careers: Careers, company: Database
) -> None:
    backend = job(company, title="Senior Backend Engineer")
    other = next(job_id for job_id in jobs(company) if job_id != backend)
    sent = [
        await careers.apply(
            backend, ip=f"198.51.100.{n}", website="filled", email=f"visitor{n}@example.com"
        )
        for n in range(1, 32)
    ]
    elsewhere = await careers.apply(other, ip="198.51.100.40", website="filled")

    assert [response.status_code for response in sent] == [202] * 30 + [429]
    assert int(sent[-1].headers["Retry-After"]) > 0
    assert elsewhere.status_code == 202


async def test_one_address_applies_three_times_a_day(careers: Careers, company: Database) -> None:
    sent = [
        await careers.apply(job(company), ip=f"203.0.113.{n}", website="filled")
        for n in range(1, 5)
    ]
    other = await careers.apply(
        job(company), ip="203.0.113.9", website="filled", email="sam.lee@example.com"
    )

    assert [response.status_code for response in sent] == [202] * 3 + [429]
    assert int(sent[-1].headers["Retry-After"]) > 0
    assert other.status_code == 202


async def test_an_application_is_kept_with_its_resume_and_answered_as_the_others(
    careers: Careers, company: Database
) -> None:
    backend = job(company, title="Senior Backend Engineer")
    before = stored(company)

    new = await careers.apply(backend)
    repeat = await careers.apply(backend)
    honeypot = await careers.apply(backend, website="filled", email="bot@example.org")
    rows = fetch_all(
        company.owner_url,
        "SELECT c.email, c.created_by, a.source, a.stage, a.created_by, a.cover_note, "
        "r.parse_status, r.uploaded_by, r.filename, f.content_type "
        "FROM app.applications a JOIN app.candidates c ON c.id = a.candidate_id "
        "JOIN app.resumes r ON r.application_id = a.id JOIN app.files f ON f.id = r.file_id "
        "WHERE a.requisition_id = %s AND c.email = 'asha.rao@example.com'",
        (backend,),
    )
    audits = fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id, channel FROM audit.audit_log WHERE action LIKE 'resume.%%'",
    )
    extractions = one(
        company.owner_url,
        "SELECT count(*) FROM app.domain_events WHERE topic = 'resume.uploaded'",
    )

    assert [response.status_code for response in (new, repeat, honeypot)] == [202] * 3
    assert new.content == repeat.content == honeypot.content
    assert rows == [
        (
            "asha.rao@example.com",
            None,
            "careers",
            "applied",
            None,
            "I would love to help build what comes next.",
            "pending",
            None,
            "Asha_Rao_Resume.pdf",
            "application/pdf",
        )
    ]
    assert audits == [("resume.uploaded", None, "ui")]
    assert extractions == 1
    # One more candidate, application, resume and file.
    assert stored(company)[:4] == tuple(count + 1 for count in before[:4])
