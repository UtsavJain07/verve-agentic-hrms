"""Recruiting for tests: requisitions, applications, interviews, scorecards and offers.

Two kinds of helpers. The builders write rows by raw SQL on a connection of the schema owner,
which row-level security does not limit but the guard triggers still watch: a row is inserted as
it is (inserts are not guarded), with the fields its CHECKs ask of its status or stage filled in;
times are the database's `now()`, dates relative to it. The API helpers make the same records
through the routes, as a person would, so their events and audit rows are the real ones.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any, Final, LiteralString

import httpx
import psycopg

from testkit.databases import fetch_all
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

OPEN_STAGES: Final = ("applied", "screening", "interview", "offer")
CLOSED_STAGES: Final = ("rejected", "withdrawn")
STAGES: Final = (*OPEN_STAGES, "hired", *CLOSED_STAGES)
COMPETENCIES: Final = (
    "role_skills",
    "problem_solving",
    "communication",
    "collaboration",
    "ownership",
)
# The reason each closed stage is written with.
CLOSING_REASONS: Final = {"rejected": "skills_mismatch", "withdrawn": "personal"}

type Connection = psycopg.Connection[Any]


def returning_id(conn: Connection, query: LiteralString, params: dict[str, Any]) -> uuid.UUID:
    """Run an INSERT ... RETURNING id and return the id."""
    row = conn.execute(query, params).fetchone()
    assert row is not None
    found: uuid.UUID = row[0]
    return found


def add_requisition(
    conn: Connection,
    *,
    hiring_manager_id: uuid.UUID,
    created_by: uuid.UUID,
    status: str = "open",
    title: str = "Probe engineer",
) -> uuid.UUID:
    """Add a requisition in the hiring manager's department and office, with two openings."""
    return returning_id(
        conn,
        "INSERT INTO app.requisitions (title, department_id, location_id, employment_type, "
        "grade_from, grade_to, openings, hired_count, hiring_manager_id, description_md, status, "
        "closed_reason, submitted_at, opened_at, closed_at, created_by, created_at, updated_at, "
        "version) "
        "SELECT %(title)s, e.department_id, e.location_id, 'full_time', NULL, NULL, 2, 0, e.id, "
        "'A job for tests.', %(status)s, "
        "CASE WHEN %(status)s = 'closed' THEN 'cancelled' END, "
        "CASE WHEN %(status)s = 'pending_approval' THEN now() END, "
        "CASE WHEN %(status)s IN ('open', 'on_hold', 'closed') THEN now() END, "
        "CASE WHEN %(status)s = 'closed' THEN now() END, "
        "%(created_by)s, now(), now(), 1 "
        "FROM app.employees e WHERE e.id = %(manager)s RETURNING id",
        {"title": title, "status": status, "created_by": created_by, "manager": hiring_manager_id},
    )


def add_candidate(conn: Connection, first_name: str, last_name: str) -> uuid.UUID:
    """Add a candidate with an example.com address made of their names."""
    email = f"{first_name}.{last_name}@example.com".lower()
    return returning_id(
        conn,
        "INSERT INTO app.candidates (first_name, last_name, email, created_at, updated_at, "
        "version) VALUES (%(first)s, %(last)s, %(email)s, now(), now(), 1) RETURNING id",
        {"first": first_name, "last": last_name, "email": email},
    )


def add_application(
    conn: Connection,
    *,
    requisition_id: uuid.UUID,
    candidate_id: uuid.UUID,
    stage: str = "applied",
    closed_from: str | None = None,
    employee_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Add an application at `stage`, and the move that created it.

    Args:
        conn: The schema owner's connection.
        requisition_id: The job.
        candidate_id: The candidate.
        stage: Where it stands.
        closed_from: For a closed stage, the stage it was closed from (`applied` by default).
        employee_id: For `hired`, the employee the candidate became.

    Returns:
        The application's id.
    """
    closed = stage in CLOSED_STAGES
    application_id = returning_id(
        conn,
        "INSERT INTO app.applications (requisition_id, candidate_id, stage, stage_entered_at, "
        "source, rejection_reason, withdrawal_reason, closed_from_stage, employee_id, hired_at, "
        "applied_at, created_at, updated_at, version) VALUES (%(requisition)s, %(candidate)s, "
        "%(stage)s, now(), 'sourced', %(rejection)s, %(withdrawal)s, %(closed_from)s, "
        "%(employee)s, CASE WHEN %(stage)s = 'hired' THEN now() END, now(), now(), now(), 1) "
        "RETURNING id",
        {
            "requisition": requisition_id,
            "candidate": candidate_id,
            "stage": stage,
            "rejection": CLOSING_REASONS["rejected"] if stage == "rejected" else None,
            "withdrawal": CLOSING_REASONS["withdrawn"] if stage == "withdrawn" else None,
            "closed_from": (closed_from or "applied") if closed else None,
            "employee": employee_id,
        },
    )
    conn.execute(
        "INSERT INTO app.application_moves (application_id, requisition_id, from_stage, "
        "to_stage, moved_at) VALUES (%s, %s, NULL, %s, now())",
        (application_id, requisition_id, stage),
    )
    return application_id


def add_interview(
    conn: Connection,
    *,
    application_id: uuid.UUID,
    panel: Sequence[uuid.UUID],
    scheduled_by: uuid.UUID,
    kind: str = "technical",
) -> uuid.UUID:
    """Add a scheduled video interview tomorrow, with a seat for each panelist."""
    interview_id = returning_id(
        conn,
        "INSERT INTO app.interviews (application_id, requisition_id, kind, starts_at, ends_at, "
        "mode, meeting_link, panel_ids, status, scheduled_by, created_at, updated_at, version) "
        "SELECT a.id, a.requisition_id, %(kind)s, now() + interval '1 day', "
        "now() + interval '1 day 1 hour', 'video', 'https://meet.example.com/probe', "
        "%(panel)s, 'scheduled', %(scheduled_by)s, now(), now(), 1 "
        "FROM app.applications a WHERE a.id = %(application)s RETURNING id",
        {
            "kind": kind,
            "panel": list(panel),
            "scheduled_by": scheduled_by,
            "application": application_id,
        },
    )
    for employee_id in panel:
        conn.execute(
            "INSERT INTO app.interview_panelists (interview_id, employee_id, application_id, "
            "requisition_id, created_at) SELECT i.id, %s, i.application_id, i.requisition_id, "
            "now() FROM app.interviews i WHERE i.id = %s",
            (employee_id, interview_id),
        )
    return interview_id


def add_scorecard(
    conn: Connection,
    *,
    interview_id: uuid.UUID,
    interviewer_id: uuid.UUID,
    rating: int = 3,
) -> uuid.UUID:
    """Add a panelist's scorecard, one rating for every competency, and submit their seat."""
    scorecard_id = returning_id(
        conn,
        "INSERT INTO app.scorecards (interview_id, interviewer_id, application_id, "
        "requisition_id, recommendation, notes, submitted_at, created_at) "
        "SELECT i.id, %(interviewer)s, i.application_id, i.requisition_id, 'yes', "
        "'Clear answers.', now(), now() FROM app.interviews i WHERE i.id = %(interview)s "
        "RETURNING id",
        {"interviewer": interviewer_id, "interview": interview_id},
    )
    for competency in COMPETENCIES:
        conn.execute(
            "INSERT INTO app.scorecard_ratings (scorecard_id, competency, rating) "
            "VALUES (%s, %s, %s)",
            (scorecard_id, competency, rating),
        )
    conn.execute(
        "UPDATE app.interview_panelists SET submitted_at = now() "
        "WHERE interview_id = %s AND employee_id = %s",
        (interview_id, interviewer_id),
    )
    return scorecard_id


def add_offer_template(conn: Connection, name: str = "Probe offer letter") -> uuid.UUID:
    """Add an active offer letter template for any type of employment."""
    return returning_id(
        conn,
        "INSERT INTO app.offer_templates (name, body_md, active, created_at, updated_at, "
        "version) VALUES (%(name)s, 'Dear {{candidate_name}}, welcome.', true, now(), now(), 1) "
        "RETURNING id",
        {"name": name},
    )


def add_offer(
    conn: Connection,
    *,
    application_id: uuid.UUID,
    template_id: uuid.UUID,
    created_by: uuid.UUID,
) -> uuid.UUID:
    """Add a draft offer on the terms of the application's requisition, starting in a month."""
    return returning_id(
        conn,
        "INSERT INTO app.offers (application_id, requisition_id, template_id, status, title, "
        "grade, department_id, location_id, manager_id, employment_type, start_date, "
        "annual_ctc, currency, expires_on, letter_md, created_by, created_at, updated_at, "
        "version) "
        "SELECT a.id, r.id, %(template)s, 'draft', r.title, 'L3', r.department_id, "
        "r.location_id, r.hiring_manager_id, r.employment_type, "
        "CAST(now() + interval '30 days' AS date), 1850000, 'INR', "
        "CAST(now() + interval '7 days' AS date), 'Dear candidate, welcome.', %(created_by)s, "
        "now(), now(), 1 "
        "FROM app.applications a JOIN app.requisitions r ON r.id = a.requisition_id "
        "WHERE a.id = %(application)s RETURNING id",
        {"template": template_id, "created_by": created_by, "application": application_id},
    )


# Through the API

API: Final = "/api/v1"
RECRUITING: Final = f"{API}/recruiting"
# The frozen clock reads 10:00 in Kolkata on Monday 26 October 2026: interviews start later.
TOMORROW_AT_TEN: Final = datetime.fromisoformat("2026-10-27T10:00:00+05:30")
DESCRIPTION: Final = "Build and run the services behind the people platform."


def if_match(version: int) -> dict[str, str]:
    """Return the `If-Match` header of a version."""
    return {"If-Match": f'"{version}"'}


def requisition_body(
    owner_url: str, hiring_manager_id: uuid.UUID, **changes: Any
) -> dict[str, Any]:
    """Return a new requisition in the hiring manager's department and office, with `changes`."""
    ((department_id, location_id),) = fetch_all(
        owner_url,
        "SELECT department_id, location_id FROM app.employees WHERE id = %s",
        (hiring_manager_id,),
    )
    return {
        "title": "Probe engineer",
        "department_id": str(department_id),
        "location_id": str(location_id),
        "employment_type": "full_time",
        "openings": 2,
        "hiring_manager_id": str(hiring_manager_id),
        "description_md": DESCRIPTION,
    } | changes


async def create_requisition(
    api: httpx.AsyncClient, headers: dict[str, str], body: Mapping[str, Any]
) -> dict[str, Any]:
    """Draft a requisition and return it."""
    response = await api.post(f"{RECRUITING}/requisitions", json=dict(body), headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def requisition_step(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition: Mapping[str, Any],
    step: str,
    body: Mapping[str, Any] | None = None,
) -> httpx.Response:
    """Take a step on a requisition (`submit`, `hold`, ...) with the version last read."""
    return await api.post(
        f"{RECRUITING}/requisitions/{requisition['id']}/{step}",
        json=dict(body) if body is not None else None,
        headers=headers | if_match(requisition["version"]),
    )


async def decide_requisition(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition_id: str,
    decision: str = "approve",
    note: str | None = None,
) -> httpx.Response:
    """Decide a requisition's pending approval in the approvals inbox."""
    inbox = await api.get(
        f"{API}/approvals", params={"status": "pending", "limit": "100"}, headers=headers
    )
    assert inbox.status_code == 200, inbox.text
    (approval,) = [item for item in inbox.json()["items"] if item["subject_id"] == requisition_id]
    return await api.post(
        f"{API}/approvals/{approval['id']}/decide",
        json={"decision": decision, "note": note},
        headers=headers | if_match(approval["version"]),
    )


async def open_requisition(
    api: httpx.AsyncClient,
    asker: dict[str, str],
    hr: dict[str, str],
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """Draft a requisition, send it to HR and have HR approve it; return it, open."""
    draft = await create_requisition(api, asker, body)
    submitted = await requisition_step(api, asker, draft, "submit")
    assert submitted.status_code == 200, submitted.text
    decided = await decide_requisition(api, hr, draft["id"])
    assert decided.status_code == 200, decided.text
    response = await api.get(f"{RECRUITING}/requisitions/{draft['id']}", headers=hr)
    assert response.status_code == 200, response.text
    opened: dict[str, Any] = response.json()
    return opened


async def add_applicant(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    requisition_id: str,
    email: str,
    **fields: str,
) -> httpx.Response:
    """Add an application through the multipart route, without a resume."""
    form = {"first_name": "Probe", "last_name": "Candidate", "email": email, "source": "sourced"}
    return await api.post(
        f"{RECRUITING}/requisitions/{requisition_id}/applications",
        data=form | fields,
        headers=headers,
    )


async def move(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    application: Mapping[str, Any],
    to_stage: str,
    **reasons: str,
) -> httpx.Response:
    """Move an application, with the version last read and an optional reason and note."""
    return await api.post(
        f"{RECRUITING}/applications/{application['id']}/move",
        json={"to_stage": to_stage} | reasons,
        headers=headers | if_match(application["version"]),
    )


async def schedule(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    application_id: str,
    panel: Sequence[uuid.UUID],
    **changes: Any,
) -> httpx.Response:
    """Schedule a one-hour video interview tomorrow at ten, with `changes`."""
    body = {
        "kind": "technical",
        "starts_at": TOMORROW_AT_TEN.isoformat(),
        "ends_at": (TOMORROW_AT_TEN + timedelta(hours=1)).isoformat(),
        "mode": "video",
        "panel": [str(person) for person in panel],
    } | changes
    return await api.post(
        f"{RECRUITING}/applications/{application_id}/interviews", json=body, headers=headers
    )


async def score(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    interview_id: str,
    rating: int = 3,
    recommendation: str = "yes",
) -> httpx.Response:
    """Submit a scorecard rating every competency the same."""
    ratings = dict.fromkeys(COMPETENCIES, rating)
    return await api.post(
        f"{RECRUITING}/interviews/{interview_id}/scorecards",
        json={"ratings": ratings, "recommendation": recommendation, "notes": "Clear answers."},
        headers=headers,
    )


def template_id(owner_url: str, employment_type: str = "full_time") -> str:
    """Return an active offer template for the type of employment, adding one when there is none.

    A template is for one type of employment, or for any (`NULL`); an offer may use only one that
    accepts its type.
    """
    rows = fetch_all(
        owner_url,
        "SELECT id FROM app.offer_templates WHERE active "
        "AND (employment_type IS NULL OR employment_type = %s) ORDER BY name",
        (employment_type,),
    )
    if rows:
        return str(rows[0][0])
    with psycopg.connect(libpq_url(owner_url)) as conn:
        return str(add_offer_template(conn))


def a_grade(owner_url: str) -> str:
    """Return a grade of the middle of the ladder, for an offer on a job without a band."""
    codes = [code for (code,) in fetch_all(owner_url, "SELECT code FROM app.grades ORDER BY rank")]
    return codes[len(codes) // 2] if codes else "L3"


def offer_body(application_id: str, template: str, **terms: Any) -> dict[str, Any]:
    """Return a new offer starting on 15 January 2027, answer by 30 November 2026, with `terms`."""
    return {
        "application_id": application_id,
        "template_id": template,
        "start_date": date(2027, 1, 15).isoformat(),
        "expires_on": date(2026, 11, 30).isoformat(),
        "annual_ctc": "1850000.00",
    } | terms


async def offer_step(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    offer: Mapping[str, Any],
    step: str,
    body: Mapping[str, Any] | None = None,
) -> httpx.Response:
    """Take a step on an offer (`send`, `accept`, ...) with the version last read."""
    return await api.post(
        f"{RECRUITING}/offers/{offer['id']}/{step}",
        json=dict(body) if body is not None else None,
        headers=headers | if_match(offer["version"]),
    )


async def every_recruiting_event(
    api: httpx.AsyncClient,
    sign_in: Callable[[Persona], dict[str, str]],
    owner_url: str,
    people: Mapping[Persona, Principal],
) -> dict[str, str]:
    """Make one event of each recruiting topic through the API, as people would.

    Arjun drafts a job and Meera approves it (`requisition.requested`, `requisition.decided`);
    Meera adds a candidate (`application.received`); Arjun schedules two interviews with Priya on
    the panel and cancels one (`interview.scheduled`, `interview.cancelled`); Priya submits a
    scorecard (`scorecard.submitted`); Meera makes an offer, sends it and records its acceptance
    (`offer.sent`, `offer.decided`). The accepted offer awaits the hire.

    Returns:
        The ids of the requisition, application, interviews and offer, by name.
    """
    arjun, meera, priya = (
        sign_in(persona) for persona in (Persona.ARJUN, Persona.MEERA, Persona.PRIYA)
    )
    hiring_manager = people[Persona.ARJUN].employee_id
    panelist = people[Persona.PRIYA].employee_id
    assert hiring_manager is not None
    assert panelist is not None
    job = await open_requisition(api, arjun, meera, requisition_body(owner_url, hiring_manager))
    added = await add_applicant(api, meera, job["id"], "every.event@example.com")
    assert added.status_code == 201, added.text
    application = added.json()
    for stage in ("screening", "interview"):
        moved = await move(api, arjun, application, stage)
        assert moved.status_code == 200, moved.text
        application = moved.json()
    kept, dropped = [
        (await schedule(api, arjun, application["id"], [panelist], kind=kind)).json()
        for kind in ("technical", "final")
    ]
    cancelled = await api.post(
        f"{RECRUITING}/interviews/{dropped['id']}/cancel",
        json={"reason": "The panel is away."},
        headers=arjun | if_match(dropped["version"]),
    )
    assert cancelled.status_code == 200, cancelled.text
    scored = await score(api, priya, kept["id"])
    assert scored.status_code == 201, scored.text
    offered = await move(api, meera, application, "offer")
    assert offered.status_code == 200, offered.text
    created = await api.post(
        f"{RECRUITING}/offers",
        json=offer_body(application["id"], template_id(owner_url), grade=a_grade(owner_url)),
        headers=meera,
    )
    assert created.status_code == 201, created.text
    sent = await offer_step(api, meera, created.json(), "send")
    accepted = await offer_step(api, meera, sent.json(), "accept")
    assert accepted.status_code == 200, accepted.text
    return {
        "requisition": job["id"],
        "application": application["id"],
        "interview": kept["id"],
        "cancelled_interview": dropped["id"],
        "offer": created.json()["id"],
    }
