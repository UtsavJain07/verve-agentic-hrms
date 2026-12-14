"""The policy library's documents through the API: upload, list, read, edit and archive.

HR and admins manage the library; everyone else reads the published policies meant for them.
After every write the passages keep their document's audience and their version's publication.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from testkit.databases import Database
from testkit.databases import fetch_all as rows_of
from testkit.jobs import Jobs
from testkit.knowledge import (
    KNOWLEDGE,
    inconsistencies,
    ingest_version,
    publish,
    upload_policy,
    upload_version,
)
from verve.modules.identity.schemas import Persona
from verve.modules.knowledge.limits import DOCUMENT_MAX_BYTES

SignIn = Callable[[Persona], dict[str, str]]
PROBLEM: Final = "urn:verve:problem:"
EVERYONE: Final = 11
# The policies each persona reads: everyone's, and those of their role, department and office.
READS: Final = {
    Persona.PRIYA: EVERYONE + 1,  # the on-call policy, for Engineering
    Persona.ARJUN: EVERYONE + 2,  # and the manager handbook
    Persona.MEERA: 15,  # HR manage the library
    Persona.KABIR: 15,
}
PNG: Final = b"\x89PNG\r\n\x1a\n" + bytes(64)


def if_match(body: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'"{body["version"]}"'}


async def listed(api: httpx.AsyncClient, headers: dict[str, str], **query: Any) -> list[str]:
    """The doc keys of every page of the library list, in order."""
    keys: list[str] = []
    cursor = None
    while True:
        params = query | ({"cursor": cursor} if cursor else {})
        response = await api.get(f"{KNOWLEDGE}/documents", params=params, headers=headers)
        assert response.status_code == 200, response.text
        keys += [card["doc_key"] for card in response.json()["items"]]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            return keys


def document_id(company: Database, doc_key: str) -> str:
    ((found,),) = rows_of(
        company.owner_url, "SELECT id FROM app.documents WHERE doc_key = %s", (doc_key,)
    )
    return str(found)


async def test_hr_uploads_a_draft_that_ingestion_indexes_and_publishing_shares(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, priya = as_(Persona.MEERA), as_(Persona.PRIYA)

    created = await upload_policy(api, meera)

    assert created.status_code == 201, created.text
    body = created.json()
    assert created.headers["ETag"] == f'"{body["version"]}"'
    assert (body["doc_key"], body["listed"], body["current"]) == ("probe-policy", False, None)
    assert (body["draft"]["number"], body["draft"]["ingest_status"]) == (1, "queued")
    assert (await api.get(f"{KNOWLEDGE}/documents/{body['id']}", headers=priya)).status_code == 404
    draft = body["draft"]["id"]
    await ingest_version(jobs.deps, company.owner_url, draft)
    version = (await api.get(f"{KNOWLEDGE}/versions/{draft}", headers=meera)).json()
    assert version["ingest_status"] == "indexed"
    published = await publish(api, meera, version)
    assert published.status_code == 200, published.text
    assert (published.json()["status"], published.json()["in_force"]) == ("published", True)
    assert "probe-policy" in await listed(api, priya)
    passages = await api.get(f"{KNOWLEDGE}/versions/{draft}/chunks", headers=priya)
    assert len(passages.json()) == version["chunk_count"] >= 1
    assert rows_of(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id IN (%s, %s) ORDER BY seq",
        (body["id"], draft),
    ) == [
        ("document.created",),
        ("document_version.uploaded",),
        ("document_version.indexed",),
        ("document_version.published",),
    ]
    assert inconsistencies(company.owner_url) == {}


@pytest.mark.parametrize(
    ("fields", "status", "problem"),
    [
        ({"data": PNG, "filename": "policy.png"}, 415, "unsupported-file-type"),
        ({"data": b"", "filename": "policy.md"}, 422, "empty-file"),
        ({"data": b"a" * (DOCUMENT_MAX_BYTES + 1)}, 413, "file-too-large"),
        ({"doc_key": "leave-policy"}, 409, "document-exists"),
        ({"audience_department_ids": [str(uuid.uuid4())]}, 422, "audience-invalid"),
        ({"effective_from": "2030-01-01"}, 422, "effective-date-invalid"),
        ({"owner_id": str(uuid.uuid4())}, 422, "validation-failed"),
    ],
    ids=["image", "empty", "too-large", "key-taken", "no-such-department", "far-ahead", "owner"],
)
async def test_an_upload_is_refused_with_its_problem(
    fields: dict[str, Any], status: int, problem: str, api: httpx.AsyncClient, as_: SignIn
) -> None:
    response = await upload_policy(api, as_(Persona.MEERA), **fields)

    assert (response.status_code, response.json()["type"]) == (status, f"{PROBLEM}{problem}")


async def test_only_those_who_manage_the_library_change_it(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    conduct = document_id(company, "code-of-conduct")
    ((version, row_version),) = rows_of(
        company.owner_url,
        "SELECT id, version FROM app.document_versions WHERE document_id = %s",
        (conduct,),
    )
    stamp = {"If-Match": f'"{row_version}"'}
    for persona in (Persona.PRIYA, Persona.ARJUN):
        headers = as_(persona)
        changes = [
            await upload_policy(api, headers),
            await upload_version(api, headers, conduct, b"# Code of conduct\n\nNew text.\n"),
            await api.patch(
                f"{KNOWLEDGE}/documents/{conduct}", json={"title": "Rules"}, headers=headers | stamp
            ),
            await api.post(f"{KNOWLEDGE}/documents/{conduct}/archive", headers=headers | stamp),
            await api.post(f"{KNOWLEDGE}/versions/{version}/publish", headers=headers | stamp),
            await api.delete(f"{KNOWLEDGE}/versions/{version}", headers=headers),
        ]
        assert [change.status_code for change in changes] == [403] * len(changes), persona


async def test_a_repeated_upload_with_its_idempotency_key_makes_one_policy(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    headers = as_(Persona.MEERA) | {"Idempotency-Key": "probe-policy"}

    first = await upload_policy(api, headers)
    again = await upload_policy(api, headers)

    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert rows_of(
        company.owner_url, "SELECT count(*) FROM app.documents WHERE doc_key = 'probe-policy'"
    ) == [(1,)]


@pytest.mark.parametrize("persona", list(READS), ids=str)
async def test_each_person_lists_the_policies_meant_for_them_by_title(
    persona: Persona, api: httpx.AsyncClient, as_: SignIn
) -> None:
    keys = await listed(api, as_(persona), limit=5)

    assert len(keys) == len(set(keys)) == READS[persona]
    assert ("compensation-guidelines" in keys) == (persona in {Persona.MEERA, Persona.KABIR})


async def test_the_list_filters_by_category_and_title_and_shows_drafts_to_hr_only(
    api: httpx.AsyncClient, as_: SignIn
) -> None:
    meera, priya = as_(Persona.MEERA), as_(Persona.PRIYA)
    await upload_policy(api, meera)

    conduct = await listed(api, priya, category="conduct")
    leave = await listed(api, priya, q="LEAVE")
    with_drafts = await listed(api, meera, include="drafts")
    priya_drafts = await listed(api, priya, include="drafts")

    assert conduct == ["code-of-conduct", "posh-policy"]
    assert leave == ["leave-policy"]
    assert "probe-policy" in with_drafts
    assert "probe-policy" not in await listed(api, meera)
    assert "probe-policy" not in priya_drafts


async def test_a_policy_meant_for_others_is_not_found(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    compensation = document_id(company, "compensation-guidelines")
    ((version,),) = rows_of(
        company.owner_url,
        "SELECT id FROM app.document_versions WHERE document_id = %s",
        (compensation,),
    )

    for path in (
        f"/documents/{compensation}",
        f"/versions/{version}",
        f"/versions/{version}/content",
        f"/versions/{version}/chunks",
        f"/versions/{version}/file",
    ):
        hidden = await api.get(f"{KNOWLEDGE}{path}", headers=as_(Persona.ARJUN))
        shown = await api.get(f"{KNOWLEDGE}{path}", headers=as_(Persona.MEERA))
        assert (hidden.status_code, shown.status_code) == (404, 200), path


async def test_an_audience_change_reaches_every_passage_at_once(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera, priya = as_(Persona.MEERA), as_(Persona.PRIYA)
    conduct = document_id(company, "code-of-conduct")
    current = (await api.get(f"{KNOWLEDGE}/documents/{conduct}", headers=meera)).json()

    stale = await api.patch(
        f"{KNOWLEDGE}/documents/{conduct}",
        json={"audience_roles": ["manager"]},
        headers=meera | {"If-Match": f'"{current["version"] + 1}"'},
    )
    changed = await api.patch(
        f"{KNOWLEDGE}/documents/{conduct}",
        json={"audience_roles": ["manager"]},
        headers=meera | if_match(current),
    )

    assert stale.status_code == 412
    assert changed.status_code == 200, changed.text
    assert changed.json()["audience"]["roles"] == ["manager"]
    assert "code-of-conduct" not in await listed(api, priya)
    assert "code-of-conduct" in await listed(api, as_(Persona.ARJUN))
    assert rows_of(
        company.owner_url,
        "SELECT DISTINCT acl_roles FROM app.document_chunks WHERE document_id = %s",
        (conduct,),
    ) == [(["manager"],)]
    assert rows_of(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log WHERE action = 'document.updated'",
    ) == [({"acl_roles": []}, {"acl_roles": ["manager"]})]
    assert inconsistencies(company.owner_url) == {}


async def test_archiving_hides_a_policy_and_its_passages_and_ends_its_changes(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera, priya = as_(Persona.MEERA), as_(Persona.PRIYA)
    leave = document_id(company, "leave-policy")
    current = (await api.get(f"{KNOWLEDGE}/documents/{leave}", headers=meera)).json()

    archived = await api.post(
        f"{KNOWLEDGE}/documents/{leave}/archive", headers=meera | if_match(current)
    )

    assert archived.status_code == 200, archived.text
    body = archived.json()
    assert (body["listed"], body["current"]) == (False, None)
    assert body["archived_at"] is not None
    assert {version["status"] for version in body["versions"]} == {"archived"}
    assert (await api.get(f"{KNOWLEDGE}/documents/{leave}", headers=priya)).status_code == 404
    assert "leave-policy" in await listed(api, meera, include="archived")
    assert "leave-policy" not in await listed(api, meera)
    renamed = await api.patch(
        f"{KNOWLEDGE}/documents/{leave}",
        json={"title": "Old leave policy"},
        headers=meera | if_match(body),
    )
    assert (renamed.status_code, renamed.json()["type"]) == (409, f"{PROBLEM}record-final")
    assert rows_of(
        company.owner_url,
        "SELECT bool_or(published) FROM app.document_chunks WHERE document_id = %s",
        (leave,),
    ) == [(False,)]
    assert inconsistencies(company.owner_url) == {}


async def test_a_policy_with_a_waiting_draft_is_not_archived(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera = as_(Persona.MEERA)
    conduct = document_id(company, "code-of-conduct")
    uploaded = await upload_version(api, meera, conduct, b"# Code of conduct\n\nNew text.\n")
    current = (await api.get(f"{KNOWLEDGE}/documents/{conduct}", headers=meera)).json()

    refused = await api.post(
        f"{KNOWLEDGE}/documents/{conduct}/archive", headers=meera | if_match(current)
    )

    assert uploaded.status_code == 201, uploaded.text
    assert (refused.status_code, refused.json()["type"]) == (409, f"{PROBLEM}draft-exists")
