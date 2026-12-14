"""A policy's versions: new drafts, publishing now or on a later day, discarding, and the reads.

The seeded leave policy is in force from 1 April with its second version; a third goes through
the API, ingestion runs as the worker would, and the nightly job supersedes on its day.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Final

import httpx

from testkit.databases import Database
from testkit.databases import fetch_all as rows_of
from testkit.jobs import ANCHOR, Jobs
from testkit.knowledge import (
    KNOWLEDGE,
    inconsistencies,
    ingest_version,
    policy_markdown,
    publish,
    upload_policy,
    upload_version,
)
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.identity.schemas import Persona
from verve.modules.knowledge.versions import apply_effective, effective_version_ids
from verve.seed.knowledge import policy_source

SignIn = Callable[[Persona], dict[str, str]]
PROBLEM: Final = "urn:verve:problem:"
NEW_LEAVE: Final = policy_markdown(
    "Leave policy", {"1. Earned leave": "Earned leave is credited at 1.5 days each month."}
)
STATUSES: Final = (
    "SELECT v.number, v.status FROM app.document_versions v "
    "JOIN app.documents d ON d.id = v.document_id WHERE d.doc_key = %s ORDER BY v.number"
)


def document_id(company: Database, doc_key: str) -> str:
    ((found,),) = rows_of(
        company.owner_url, "SELECT id FROM app.documents WHERE doc_key = %s", (doc_key,)
    )
    return str(found)


def published_passages(company: Database, doc_key: str) -> list[tuple[Any, ...]]:
    """Each version's number and whether its passages are published."""
    return rows_of(
        company.owner_url,
        "SELECT v.number, bool_and(c.published) FROM app.document_chunks c "
        "JOIN app.document_versions v ON v.id = c.version_id "
        "JOIN app.documents d ON d.id = v.document_id WHERE d.doc_key = %s "
        "GROUP BY v.number ORDER BY v.number",
        (doc_key,),
    )


async def indexed_draft(
    api: httpx.AsyncClient,
    meera: dict[str, str],
    company: Database,
    jobs: Jobs,
    doc_key: str,
    **fields: Any,
) -> dict[str, Any]:
    """Upload a new version of a seeded policy, ingest it, and return it as the API shows it."""
    uploaded = await upload_version(api, meera, document_id(company, doc_key), NEW_LEAVE, **fields)
    assert uploaded.status_code == 201, uploaded.text
    await ingest_version(jobs.deps, company.owner_url, uploaded.json()["id"])
    response = await api.get(f"{KNOWLEDGE}/versions/{uploaded.json()['id']}", headers=meera)
    version: dict[str, Any] = response.json()
    return version


async def test_a_new_version_is_a_draft_and_a_policy_has_one_draft_at_a_time(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera = as_(Persona.MEERA)
    leave = document_id(company, "leave-policy")

    first = await upload_version(api, meera, leave, NEW_LEAVE, change_note="Shorter.")
    second = await upload_version(api, meera, leave, NEW_LEAVE + b"\nMore.\n")

    assert first.status_code == 201, first.text
    body = first.json()
    assert (body["number"], body["status"], body["ingest_status"]) == (3, "draft", "queued")
    assert (body["effective_from"], body["change_note"]) == (ANCHOR.isoformat(), "Shorter.")
    assert (second.status_code, second.json()["type"]) == (409, f"{PROBLEM}draft-exists")
    assert inconsistencies(company.owner_url) == {}


async def test_the_same_file_as_the_latest_version_is_not_a_new_version(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    same = policy_source("leave-policy.md").encode()

    response = await upload_version(
        api, as_(Persona.MEERA), document_id(company, "leave-policy"), same
    )

    assert (response.status_code, response.json()["type"]) == (409, f"{PROBLEM}version-unchanged")


async def test_a_later_version_takes_effect_after_the_one_in_force(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera = as_(Persona.MEERA)
    leave = document_id(company, "leave-policy")

    for day in ("2026-04-01", "2026-03-01", (ANCHOR - timedelta(days=1)).isoformat()):
        response = await upload_version(api, meera, leave, NEW_LEAVE, effective_from=day)
        assert (response.status_code, response.json()["type"]) == (
            422,
            f"{PROBLEM}effective-date-invalid",
        ), day


async def test_publishing_a_version_in_effect_today_supersedes_the_one_before(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, priya = as_(Persona.MEERA), as_(Persona.PRIYA)
    draft = await indexed_draft(api, meera, company, jobs, "leave-policy", title="Leave rules")

    published = await publish(api, meera, draft)

    assert published.status_code == 200, published.text
    assert (published.json()["status"], published.json()["in_force"]) == ("published", True)
    assert rows_of(company.owner_url, STATUSES, ("leave-policy",)) == [
        (1, "superseded"),
        (2, "superseded"),
        (3, "published"),
    ]
    assert published_passages(company, "leave-policy") == [(1, False), (2, False), (3, True)]
    card = (await api.get(f"{KNOWLEDGE}/documents/{draft['document_id']}", headers=priya)).json()
    assert (card["title"], card["current"]["number"]) == ("Leave rules", 3)
    assert inconsistencies(company.owner_url) == {}


async def test_a_scheduled_version_takes_effect_on_its_day(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera = as_(Persona.MEERA)
    # Before the remote work policy's second version takes effect, on 1 November.
    later = ANCHOR + timedelta(days=3)
    draft = await indexed_draft(
        api, meera, company, jobs, "code-of-conduct", effective_from=later.isoformat()
    )

    conduct = uuid.UUID(draft["document_id"])

    published = await publish(api, meera, draft)
    async with transaction(jobs.deps.sessions, system_context("test")) as session:
        before = await effective_version_ids(session, ANCHOR, document_id=conduct)
        early = await apply_effective(session, later - timedelta(days=1))
        on_the_day = await apply_effective(session, later)
        again = await apply_effective(session, later)
        after = await effective_version_ids(session, later, document_id=conduct)

    assert (published.json()["scheduled"], published.json()["in_force"]) == (True, False)
    assert (early, on_the_day, again) == (0, 1, 0)
    assert str(after[0]) == draft["id"] != str(before[0])
    assert rows_of(company.owner_url, STATUSES, ("code-of-conduct",)) == [
        (1, "superseded"),
        (2, "published"),
    ]
    assert published_passages(company, "code-of-conduct") == [(1, False), (2, True)]
    assert inconsistencies(company.owner_url) == {}


async def test_only_an_indexed_draft_is_published_with_the_version_last_read(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera = as_(Persona.MEERA)
    uploaded = await upload_version(api, meera, document_id(company, "code-of-conduct"), NEW_LEAVE)
    queued = uploaded.json()

    unindexed = await publish(api, meera, queued)
    await ingest_version(jobs.deps, company.owner_url, queued["id"])
    stale = await publish(api, meera, queued | {"version": queued["version"] + 1})
    done = await publish(api, meera, queued)
    twice = await publish(api, meera, done.json())

    assert (unindexed.status_code, unindexed.json()["type"]) == (409, f"{PROBLEM}not-indexed")
    assert stale.status_code == 412
    assert done.status_code == 200, done.text
    assert (twice.status_code, twice.json()["type"]) == (409, f"{PROBLEM}version-state")


async def test_discarding_a_draft_removes_it_with_its_passages(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera = as_(Persona.MEERA)
    draft = await indexed_draft(api, meera, company, jobs, "leave-policy")
    ((published,),) = rows_of(
        company.owner_url,
        "SELECT id FROM app.document_versions WHERE status = 'published' AND document_id = %s",
        (draft["document_id"],),
    )

    discarded = await api.delete(f"{KNOWLEDGE}/versions/{draft['id']}", headers=meera)
    refused = await api.delete(f"{KNOWLEDGE}/versions/{published}", headers=meera)

    assert discarded.status_code == 204
    assert (await api.get(f"{KNOWLEDGE}/versions/{draft['id']}", headers=meera)).status_code == 404
    assert rows_of(
        company.owner_url,
        "SELECT count(*) FROM app.document_chunks WHERE version_id = %s",
        (draft["id"],),
    ) == [(0,)]
    assert (refused.status_code, refused.json()["type"]) == (409, f"{PROBLEM}version-state")
    assert inconsistencies(company.owner_url) == {}


async def test_discarding_the_only_draft_of_a_new_policy_removes_the_policy(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera = as_(Persona.MEERA)
    created = (await upload_policy(api, meera)).json()

    discarded = await api.delete(f"{KNOWLEDGE}/versions/{created['draft']['id']}", headers=meera)

    assert discarded.status_code == 204
    assert (
        await api.get(f"{KNOWLEDGE}/documents/{created['id']}", headers=meera)
    ).status_code == 404
    assert rows_of(
        company.owner_url, "SELECT count(*) FROM app.documents WHERE doc_key = 'probe-policy'"
    ) == [(0,)]


async def test_a_reader_reads_the_text_passages_and_file_of_the_version_in_force(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    priya, meera = as_(Persona.PRIYA), as_(Persona.MEERA)
    ((current, superseded, data),) = rows_of(
        company.owner_url,
        "SELECT (SELECT id FROM app.document_versions WHERE document_id = d.id AND number = 2), "
        "(SELECT id FROM app.document_versions WHERE document_id = d.id AND number = 1), "
        "(SELECT f.data FROM app.files f JOIN app.document_versions v ON v.file_id = f.id "
        "WHERE v.document_id = d.id AND v.number = 2) "
        "FROM app.documents d WHERE d.doc_key = 'leave-policy'",
    )

    content = await api.get(f"{KNOWLEDGE}/versions/{current}/content", headers=priya)
    passages = await api.get(f"{KNOWLEDGE}/versions/{current}/chunks", headers=priya)
    download = await api.get(f"{KNOWLEDGE}/versions/{current}/file", headers=priya)
    older = await api.get(f"{KNOWLEDGE}/versions/{superseded}", headers=priya)
    older_for_hr = await api.get(f"{KNOWLEDGE}/versions/{superseded}", headers=meera)

    assert content.status_code == 200, content.text
    assert content.json()["text"].startswith("SYNTHETIC POLICY.")
    assert [passage["ordinal"] for passage in passages.json()] == list(range(len(passages.json())))
    assert download.content == bytes(data)
    assert download.headers["Content-Disposition"].startswith("attachment;")
    assert (older.status_code, older_for_hr.status_code) == (404, 200)
    assert older_for_hr.json()["status"] == "superseded"
