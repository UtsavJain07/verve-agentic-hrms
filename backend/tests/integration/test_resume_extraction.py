"""Reading a resume's text: the child process within its limits, and the consumer of uploads.

The child runs as the worker runs it, `python -I -m verve.modules.files.extract_child`, on files
built in code. The consumer's tests attach resumes to applications of the seeded company, relay
their events and run a worker until the queue is empty: every outcome is stored, and the worker
always goes on to the next job.
"""

import hashlib
import time
import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import psycopg
import pytest

from testkit import LogCapture, files
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.recruiting import add_application, add_candidate
from testkit.rls import persona_principals, sessions_on, user_context
from testkit.talent import one
from testkit.timing import budget
from verve.core.db import libpq_url, transaction
from verve.core.storage import CheckedUpload, FileKind
from verve.modules.files import extract
from verve.modules.files.extract import (
    LOCKED_REASON,
    NO_TEXT_REASON,
    Extraction,
    ExtractionStatus,
    extract_text,
)
from verve.modules.files.limits import EXTRACT_MAX_CHARACTERS
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting import resumes

APPLICATIONS: Final = "/api/v1/recruiting/applications"
# Long enough to start the reader, read a page and answer; far too short to start it.
STOPPED_AT_ONCE: Final = 0.001
STOP_SECONDS: Final = 2.0
TWENTY_PAGES: Final = "\n\n".join(f"Page {number}" for number in range(1, 21))
SLOW: Final = files.text_pdf("This reader runs out of time.")

type Expected = tuple[str, bool, int | None, int | None, str | None]

# What each file is stored as, and what reading it gives: status, truncated, pages, characters
# and the reason.
CASES: Final[dict[str, tuple[FileKind, bytes, Expected]]] = {
    "pdf": (FileKind.PDF, files.text_pdf("Hello", "World"), ("parsed", False, 1, 11, None)),
    "docx": (FileKind.DOCX, files.text_docx("Hello", "World"), ("parsed", False, None, 11, None)),
    "thirty-pages": (
        FileKind.PDF,
        files.numbered_pages_pdf(30),
        ("parsed", True, 30, len(TWENTY_PAGES), None),
    ),
    "long-text": (
        FileKind.PDF,
        files.long_text_pdf(),
        ("parsed", True, 15, EXTRACT_MAX_CHARACTERS, None),
    ),
    "scan": (FileKind.PDF, files.scanned_pdf(), ("empty", False, 1, None, NO_TEXT_REASON)),
    "locked": (FileKind.PDF, files.locked_pdf(), ("encrypted", False, None, None, LOCKED_REASON)),
    "truncated": (FileKind.PDF, files.truncated_pdf(), ("unreadable", False, None, None, "")),
    "garbage": (FileKind.PDF, files.garbage_pdf(), ("unreadable", False, None, None, "")),
    "zip-bomb": (FileKind.DOCX, files.zip_bomb_docx(), ("unreadable", False, None, None, "")),
    "doctype": (FileKind.DOCX, files.doctype_docx(), ("unreadable", False, None, None, "")),
    "time-limit": (FileKind.PDF, SLOW, ("timed_out", False, None, None, "")),
}


def checked(kind: FileKind, data: bytes, name: str = "resume") -> CheckedUpload:
    """An upload as `check_upload` would pass it, for files the upload would refuse too."""
    extension = ".pdf" if kind is FileKind.PDF else ".docx"
    return CheckedUpload(
        kind=kind, data=data, sha256=hashlib.sha256(data).digest(), filename=name + extension
    )


def new_applications(company: Database, count: int) -> list[uuid.UUID]:
    """Add `count` applications to the open Senior Backend Engineer job."""
    job = one(
        company.owner_url,
        "SELECT id FROM app.requisitions WHERE title = 'Senior Backend Engineer' "
        "AND status = 'open'",
    )
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        return [
            add_application(
                conn,
                requisition_id=job,
                candidate_id=add_candidate(conn, f"Reader{number}", "Case"),
            )
            for number in range(count)
        ]


async def attach(company: Database, *uploads: tuple[uuid.UUID, CheckedUpload]) -> None:
    """Attach each upload to its application for Meera, in turn, as the upload route does."""
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    # One session factory, so every row gets an id of its own.
    async with sessions_on(company.app_url) as sessions:
        for application, upload in uploads:
            async with transaction(sessions, user_context(meera)) as session:
                await resumes.attach_resume(session, application, upload, uploaded_by=meera.user_id)


def outcomes(company: Database, applications: list[uuid.UUID]) -> list[tuple[Any, ...]]:
    """What reading each application's resume stored, in the order given."""
    rows = fetch_all(
        company.owner_url,
        "SELECT application_id, parse_status, text_truncated, pages, char_length(text), "
        "parse_error, parsed_at IS NOT NULL, version, text FROM app.resumes "
        "WHERE application_id = ANY(%s)",
        (applications,),
    )
    by_application = {row[0]: row[1:] for row in rows}
    return [by_application[application] for application in applications]


async def run_jobs(jobs: Jobs) -> None:
    """Hand the events to their jobs, then run a worker until the queue is empty."""
    await jobs.relay().drain()
    await jobs.work()


def limited_for_slow_files(real: Callable[..., Any]) -> Callable[..., Any]:
    """`extract_text`, stopped at once for the slow file and as configured for the others."""

    async def read(data: bytes, kind: FileKind, **options: Any) -> Extraction:
        if data == SLOW:
            options["wall_seconds"] = STOPPED_AT_ONCE
        result: Extraction = await real(data, kind, **options)
        return result

    return read


@pytest.mark.parametrize("case", [case for case in CASES if case != "time-limit"])
async def test_the_reader_process_reads_each_file_within_its_limits(case: str) -> None:
    kind, data, (status, truncated, pages, characters, reason) = CASES[case]

    extraction = await extract_text(data, kind)

    assert extraction.status == status
    assert extraction.truncated is truncated
    assert extraction.pages == pages
    assert len(extraction.text or "") == (characters or 0)
    assert (extraction.error or "").startswith(reason or "")


async def test_a_reader_out_of_time_is_stopped() -> None:
    started = time.perf_counter()

    extraction = await extract_text(SLOW, FileKind.PDF, wall_seconds=STOPPED_AT_ONCE)
    elapsed = time.perf_counter() - started

    assert extraction.status is ExtractionStatus.TIMED_OUT
    assert extraction.text is None
    assert elapsed < budget(STOP_SECONDS)


async def test_a_reader_that_fails_to_answer_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "CHILD_MODULE", "verve.modules.files.no_such_reader")

    extraction = await extract_text(files.text_pdf("Hello"), FileKind.PDF)

    assert extraction == Extraction(
        ExtractionStatus.UNREADABLE,
        error="The reader stopped without an answer (exit status 1).",
    )


async def test_a_kind_the_reader_does_not_read_is_unreadable() -> None:
    extraction = await extract_text(b"\x89PNG\r\n\x1a\n", FileKind.PNG)

    assert extraction == Extraction(ExtractionStatus.UNREADABLE, error="Unknown kind of file.")


async def test_every_outcome_is_stored_and_the_worker_goes_on(
    company: Database, jobs: Jobs, logs: LogCapture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resumes, "extract_text", limited_for_slow_files(extract_text))
    applications = new_applications(company, len(CASES))
    await attach(
        company,
        *(
            (application, checked(kind, data, case))
            for application, (case, (kind, data, _)) in zip(
                applications, CASES.items(), strict=True
            )
        ),
    )

    await run_jobs(jobs)
    stored = outcomes(company, applications)

    for (case, (_, _, expected)), row in zip(CASES.items(), stored, strict=True):
        status, truncated, pages, characters, reason = expected
        assert row[:4] == (status, truncated, pages, characters), case
        assert (row[4] or "").startswith(reason or ""), case
        # Reading the text is no upload: the version, which If-Match names, stays.
        assert row[5:7] == (True, 1), case
    assert stored[0][7] == "Hello\nWorld"
    assert stored[2][7] == TWENTY_PAGES
    extracted = logs.events("resume_extracted")
    assert sorted(record["status"] for record in extracted) == sorted(
        expected[0] for _, _, expected in CASES.values()
    )
    # Logs say how reading went, never what the text says.
    assert "Hello" not in logs.text
    assert "Page 7" not in logs.text


async def test_an_older_upload_leaves_the_newer_one_alone(
    company: Database, jobs: Jobs, logs: LogCapture
) -> None:
    (application,) = new_applications(company, 1)
    await attach(
        company,
        (application, checked(FileKind.PDF, files.text_pdf("Older"))),
        (application, checked(FileKind.DOCX, files.text_docx("Newer"))),
    )

    await run_jobs(jobs)

    assert outcomes(company, [application])[0][0] == "parsed"
    assert outcomes(company, [application])[0][7] == "Newer"
    assert outcomes(company, [application])[0][6] == 2
    assert len(logs.events("resume_extracted")) == 1
    assert len(logs.events("resume_extract_superseded")) == 1


async def test_an_event_that_is_gone_is_skipped(jobs: Jobs, logs: LogCapture) -> None:
    await resumes.extract(jobs.deps, uuid.uuid4())

    assert len(logs.events("event_gone")) == 1


async def test_the_etag_stays_valid_while_the_text_is_read(
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    company: Database,
    jobs: Jobs,
) -> None:
    (application,) = new_applications(company, 1)
    meera = as_(Persona.MEERA)
    resume = f"{APPLICATIONS}/{application}/resume"
    first = files.text_pdf("First upload")
    await api.put(resume, files={"resume": ("first.pdf", first)}, headers=meera)

    await run_jobs(jobs)
    read = await api.get(resume, headers=meera)
    replaced = await api.put(
        resume,
        files={"resume": ("second.pdf", files.text_pdf("Second upload"))},
        headers=meera | {"If-Match": read.headers["ETag"]},
    )

    assert (read.json()["parse_status"], read.json()["text"]) == ("parsed", "First upload")
    assert read.headers["ETag"] == '"1"'
    assert replaced.status_code == 202
    assert replaced.json()["version"] == 2
