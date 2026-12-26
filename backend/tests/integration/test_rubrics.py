"""A job's screening rubric: drafted or written by HR, approved by another HR person, then used.

Meera writes the rubrics of the seeded Senior Backend Engineer opening and Rohan, the other HR
person, decides them in the approvals inbox. Nothing is screened until a revision is approved.
"""

import uuid
from collections.abc import Callable
from datetime import date
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import LogCapture, SettingsMaker
from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.recruiting import API, RECRUITING, decide_requisition, if_match
from testkit.screening import (
    CRITERIA,
    approve_rubric,
    backend_job,
    criteria_body,
    request_screening,
    submit_rubric,
    write_rubric,
)
from verve.core.config import AppProfile
from verve.core.db import libpq_url
from verve.main import create_app
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

CHECK_VIOLATION: Final = "23514"


def problem(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["type"].rpartition(":")[2]


def new_criterion(name: str, weight: int, *, must_have: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "description": f"Shows {name} in shipped work.",
        "weight": weight,
        "must_have": must_have,
    }


# Bodies that break a rule of the rubric itself, each with every field valid on its own.
INVALID: Final = {
    "three criteria": [
        new_criterion("Python", 40),
        new_criterion("SQL", 30),
        new_criterion("Go", 30),
    ],
    "nine criteria": [new_criterion(f"Skill {n}", 12 if n < 9 else 4) for n in range(1, 10)],
    "weights of 99": [
        new_criterion("Python", 33),
        new_criterion("SQL", 33),
        new_criterion("Go", 32),
        new_criterion("Docs", 1),
    ],
    "weights of 101": [
        new_criterion("Python", 33),
        new_criterion("SQL", 33),
        new_criterion("Go", 33),
        new_criterion("Docs", 2),
    ],
    "one name twice": [
        new_criterion("Python", 25),
        new_criterion("python ", 25),
        new_criterion("Go", 25),
        new_criterion("SQL", 25),
    ],
}


@pytest.fixture
def company_app(
    make_settings: SettingsMaker, company: Database, logs: LogCapture, anchor: date
) -> FastAPI:
    """The API on a copy of the company, drafting rubrics on the fake provider."""
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=anchor, database_url=company.app_url
    )
    app = create_app(settings, gateway=fake_gateway())
    logs.start()
    return app


@pytest.fixture
def job(company: Database) -> uuid.UUID:
    return backend_job(company.owner_url)


async def written(
    api: httpx.AsyncClient, headers: dict[str, str], job: uuid.UUID
) -> dict[str, Any]:
    response = await write_rubric(api, headers, job)
    assert response.status_code == 201, response.text
    found: dict[str, Any] = response.json()
    return found


async def view(api: httpx.AsyncClient, headers: dict[str, str], job: uuid.UUID) -> dict[str, Any]:
    response = await api.get(f"{RECRUITING}/requisitions/{job}/rubric", headers=headers)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def approvals_of(company: Database, rubric_id: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        company.owner_url,
        "SELECT subject_type, approver_rule, status FROM app.approvals WHERE subject_id = %s",
        (rubric_id,),
    )


def audited(company: Database, rubric_id: str) -> list[str]:
    rows = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_type = 'rubric' AND entity_id = %s "
        "ORDER BY seq",
        (rubric_id,),
    )
    return [action for (action,) in rows]


@pytest.mark.parametrize("case", list(INVALID))
async def test_a_rubric_has_4_to_8_criteria_of_distinct_names_weighing_100(
    api: httpx.AsyncClient, as_: SignIn, job: uuid.UUID, case: str
) -> None:
    response = await api.post(
        f"{RECRUITING}/requisitions/{job}/rubric",
        json={"criteria": INVALID[case]},
        headers=as_(Persona.MEERA),
    )

    assert problem(response) == (422, "rubric-invalid")


async def test_a_criterion_weighing_nothing_is_an_invalid_field(
    api: httpx.AsyncClient, as_: SignIn, job: uuid.UUID
) -> None:
    criteria = [new_criterion("Python", 50), new_criterion("SQL", 50), new_criterion("Go", 0)]

    response = await api.post(
        f"{RECRUITING}/requisitions/{job}/rubric",
        json={"criteria": [*criteria, new_criterion("Docs", 0)]},
        headers=as_(Persona.MEERA),
    )

    assert problem(response) == (422, "validation-failed")


async def test_hr_writes_a_draft_that_keeps_its_ids_across_edits(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)
    draft = await written(api, meera, job)
    # The last three keep their ids with new weights; the new one takes the free `c1`.
    kept = [
        criterion.model_dump() | {"weight": weight}
        for criterion, weight in zip(CRITERIA[1:], (30, 20, 10), strict=True)
    ]

    edited = await api.put(
        f"{RECRUITING}/rubrics/{draft['id']}",
        json={"criteria": [*kept, new_criterion("Code review", 40)]},
        headers=meera | if_match(draft["version"]),
    )

    assert (draft["status"], draft["revision"], draft["drafted_by_ai"]) == ("draft", 1, False)
    assert [c["id"] for c in draft["criteria"]] == ["c1", "c2", "c3", "c4"]
    assert edited.status_code == 200, edited.text
    assert [(c["id"], c["weight"]) for c in edited.json()["criteria"]] == [
        ("c2", 30),
        ("c3", 20),
        ("c4", 10),
        ("c1", 40),
    ]
    assert audited(company, draft["id"]) == ["rubric.created", "rubric.updated"]


async def test_the_model_drafts_from_the_job_description(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)

    drafted = await api.post(f"{RECRUITING}/requisitions/{job}/rubric/draft", headers=meera)
    again = await api.post(f"{RECRUITING}/requisitions/{job}/rubric/draft", headers=meera)

    assert drafted.status_code == 201, drafted.text
    body = drafted.json()
    assert (body["status"], body["drafted_by_ai"]) == ("draft", True)
    assert 4 <= len(body["criteria"]) <= 8
    assert sum(c["weight"] for c in body["criteria"]) == 100
    assert body["provenance"]["prompt_id"] == "recruiting.rubric"
    assert body["provenance"]["source"] == "fake"
    assert problem(again) == (409, "rubric-draft-exists")
    assert audited(company, body["id"]) == ["rubric.drafted"]


async def test_a_job_without_a_description_has_nothing_to_draft_from(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute("UPDATE app.requisitions SET description_md = ' ' WHERE id = %s", (job,))

    response = await api.post(
        f"{RECRUITING}/requisitions/{job}/rubric/draft", headers=as_(Persona.MEERA)
    )

    assert problem(response) == (422, "rubric-invalid")


async def test_submitting_opens_one_hr_approval_that_the_author_cannot_decide(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)
    draft = await written(api, meera, job)

    submitted = await submit_rubric(api, meera, draft)
    inbox = await api.get(
        f"{API}/approvals", params={"mine": "true", "status": "pending"}, headers=meera
    )
    ((approval_id, version),) = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.approvals WHERE subject_id = %s",
        (draft["id"],),
    )
    refused = await api.post(
        f"{API}/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=meera | if_match(version),
    )

    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_approval"
    assert submitted.json()["approval_id"] == str(approval_id)
    assert approvals_of(company, draft["id"]) == [("rubric", "hr", "pending")]
    assert draft["id"] not in [item["subject_id"] for item in inbox.json()["items"]]
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "Nobody decides their own request.",
    )


async def test_the_database_refuses_an_approval_its_requester_decides(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)
    draft = await written(api, meera, job)
    assert (await submit_rubric(api, meera, draft)).status_code == 200

    with (
        psycopg.connect(libpq_url(company.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation) as refused,
    ):
        # Named by the reporting line rather than left to HR, the approver would be its author.
        conn.execute(
            "UPDATE app.approvals SET approver_rule = 'manager', approver_id = requested_by "
            "WHERE subject_id = %s",
            (draft["id"],),
        )

    assert refused.value.sqlstate == CHECK_VIOLATION
    assert refused.value.diag.constraint_name == "ck_approvals_not_own_approver"


async def test_only_a_draft_changes_or_is_submitted(
    api: httpx.AsyncClient, as_: SignIn, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)
    draft = await written(api, meera, job)
    pending = (await submit_rubric(api, meera, draft)).json()

    edited = await api.put(
        f"{RECRUITING}/rubrics/{pending['id']}",
        json={"criteria": criteria_body()},
        headers=meera | if_match(pending["version"]),
    )
    resubmitted = await submit_rubric(api, meera, pending)
    another = await write_rubric(api, meera, job)

    assert problem(edited) == (409, "rubric-not-editable")
    assert problem(resubmitted) == (409, "rubric-not-editable")
    assert problem(another) == (409, "rubric-draft-exists")


async def test_approval_makes_a_revision_current_and_supersedes_the_one_before(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)
    first = await approve_rubric(api, meera, rohan, job)

    second = await approve_rubric(api, meera, rohan, job, CRITERIA[::-1])
    rubrics = await view(api, meera, job)

    assert (first["revision"], second["revision"]) == (1, 2)
    assert rubrics["approved"]["id"] == second["id"]
    assert rubrics["open"] is None
    assert [(r["revision"], r["status"]) for r in rubrics["history"]] == [
        (2, "approved"),
        (1, "superseded"),
    ]
    assert audited(company, first["id"]) == [
        "rubric.created",
        "rubric.submitted",
        "rubric.approved",
        "rubric.superseded",
    ]


async def test_a_rejected_revision_is_followed_by_a_new_draft(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> None:
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)
    draft = await written(api, meera, job)
    assert (await submit_rubric(api, meera, draft)).status_code == 200

    rejected = await decide_requisition(api, rohan, draft["id"], "reject", "Weigh SQL higher.")
    next_draft = await written(api, meera, job)
    rubrics = await view(api, meera, job)

    assert rejected.status_code == 200, rejected.text
    assert rubrics["approved"] is None
    assert rubrics["open"]["id"] == next_draft["id"]
    assert [(r["revision"], r["status"]) for r in rubrics["history"]] == [
        (2, "draft"),
        (1, "rejected"),
    ]
    assert audited(company, draft["id"])[-1] == "rubric.rejected"


async def test_screening_waits_for_an_approved_rubric(
    api: httpx.AsyncClient, as_: SignIn, job: uuid.UUID
) -> None:
    meera = as_(Persona.MEERA)

    without = await request_screening(api, meera, job)
    draft = await written(api, meera, job)
    with_a_draft = await request_screening(api, meera, job)
    assert (await submit_rubric(api, meera, draft)).status_code == 200
    while_pending = await request_screening(api, meera, job)

    for response in (without, with_a_draft, while_pending):
        assert problem(response) == (409, "rubric-not-approved")


async def test_only_hr_and_admins_write_rubrics(
    api: httpx.AsyncClient, as_: SignIn, job: uuid.UUID
) -> None:
    for persona in (Persona.PRIYA, Persona.ARJUN):
        response = await write_rubric(api, as_(persona), job)

        assert response.status_code == 403, response.text
