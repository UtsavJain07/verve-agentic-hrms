"""The pipeline through the API: moves by every role, the board, and the hire's two steps.

Job A is open and Arjun hires for it; a second manager hires for other jobs and sits on no panel
of job A, and Priya, an employee, sits on the panels. Every cell of the transition table is tried
by each role on an application of its own, written at the starting stage by raw SQL. The frozen
clock reads 10:00 in Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from typing import Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.people import someone
from testkit.recruiting import (
    RECRUITING,
    add_application,
    add_candidate,
    add_interview,
    add_offer,
    add_offer_template,
    add_requisition,
    every_recruiting_event,
    if_match,
    move,
)
from testkit.rls import sessions_on, user_context
from verve.core.db import libpq_url, transaction
from verve.core.errors import PreconditionFailed
from verve.core.security import Principal
from verve.modules.events.models import Topic
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting import applications, offers, pipeline, requisitions
from verve.modules.recruiting.errors import (
    AlreadyHired,
    OfferNotAccepted,
    RequisitionFilled,
)
from verve.modules.recruiting.messages import RECIPIENTS as RECRUITING_RECIPIENTS
from verve.modules.recruiting.models import ApplicationStage

PROBLEM: Final = "urn:verve:problem:"
STAGES: Final = ("applied", "screening", "interview", "offer", "hired", "rejected", "withdrawn")
# The transition table, from each stage (rows) to each stage (columns, in STAGES' order):
# = nothing changes; M the hiring manager, HR or an admin; H HR only; P HR only, without a live
# offer; C a close, with a reason (from offer as P); R a reopen to the stage it was closed from;
# 1-4 refused with 409 application-stage.
TABLE: Final = {
    "applied": "=M112CC",
    "screening": "M=M12CC",
    "interview": "1M=H2CC",
    "offer": "11P=2PP",
    "hired": "3333=33",
    "rejected": "RRRR2=4",
    "withdrawn": "RRRR24=",
}
MOVERS: Final = ("hiring_manager", "hr", "admin")
ROLES: Final = (*MOVERS, "panelist", "other_manager")
REASONS: Final = {"rejected": "skills_mismatch", "withdrawn": "personal"}
RECRUITING_TOPICS: Final[tuple[Topic, ...]] = tuple(RECRUITING_RECIPIENTS)


def expected_status(role: str, start: str, target: str) -> int:
    """What the API answers a role trying to move an application from `start` to `target`."""
    if role == "panelist":
        return 403  # an employee holds no recruiting.write
    if role == "other_manager":
        return 404  # they cannot see the application at all
    cell = TABLE[start][STAGES.index(target)]
    hr = role == "hr"
    if cell in "=MC":
        # A close from Offer is HR's too.
        return 403 if cell == "C" and start == "offer" and not hr else 200
    if cell in "HP":
        return 200 if hr else 403
    if cell == "R":
        # Reopened to where it was closed: only HR moves a candidate into Offer.
        return 403 if target == "offer" and not hr else 200
    return 409


@pytest.fixture
def cast(company: Database, people: dict[Persona, Principal]) -> dict[str, Principal]:
    """The people of this module by role, with a second manager and two other employees."""
    arjun, priya = people[Persona.ARJUN], people[Persona.PRIYA]
    return {
        "hiring_manager": arjun,
        "hr": people[Persona.MEERA],
        "admin": people[Persona.KABIR],
        "panelist": priya,
        "other_manager": someone(
            company.owner_url, "u.role = 'manager' AND e.id <> %s", (arjun.employee_id,)
        ),
    }


@pytest.fixture
def job_a(company: Database, cast: dict[str, Principal]) -> uuid.UUID:
    """Job A, open, hired for by Arjun."""
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        return add_requisition(
            conn,
            hiring_manager_id=employee(cast["hiring_manager"]),
            created_by=cast["hr"].user_id,
            title="Senior probe engineer",
        )


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
def sign_in(company_app: FastAPI, cast: dict[str, Principal]) -> Callable[[str], dict[str, str]]:
    """Headers that sign in as one of the cast, by role."""

    def headers(role: str) -> dict[str, str]:
        return bearer(company_app, cast[role])

    return headers


def stage_of(company: Database, application_id: uuid.UUID) -> tuple[str, int]:
    ((stage, moves),) = fetch_all(
        company.owner_url,
        "SELECT a.stage, (SELECT count(*) FROM app.application_moves m "
        "WHERE m.application_id = a.id) FROM app.applications a WHERE a.id = %s",
        (application_id,),
    )
    return stage, moves


def hired_people(company: Database, count: int) -> list[uuid.UUID]:
    """Return employees who are nobody's hire yet, for applications written at `hired`."""
    rows = fetch_all(
        company.owner_url,
        "SELECT id FROM app.employees WHERE status = 'active' ORDER BY code DESC LIMIT %s",
        (count,),
    )
    return [person for (person,) in rows]


@pytest.mark.parametrize("role", ROLES)
async def test_every_cell_of_the_table_answers_each_role_as_the_contract_says(
    api: httpx.AsyncClient,
    company: Database,
    cast: dict[str, Principal],
    job_a: uuid.UUID,
    sign_in: Callable[[str], dict[str, str]],
    role: str,
) -> None:
    cells = [(start, target) for start in STAGES for target in STAGES]
    hires = iter(hired_people(company, len(STAGES)))
    written: dict[tuple[str, str], uuid.UUID] = {}
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        for number, (start, target) in enumerate(cells):
            candidate = add_candidate(conn, "Cell", f"{role}{number}")
            written[start, target] = add_application(
                conn,
                requisition_id=job_a,
                candidate_id=candidate,
                stage=start,
                # A closed application reopens where it was closed: here, the target.
                closed_from=target if target in STAGES[:4] else "applied",
                employee_id=next(hires) if start == "hired" else None,
            )
            add_interview(
                conn,
                application_id=written[start, target],
                panel=[employee(cast["panelist"])],
                scheduled_by=cast["hr"].user_id,
            )

    outcomes = {}
    for start, target in cells:
        reason = {"reason": REASONS[target]} if target in REASONS else {}
        response = await move(
            api,
            sign_in(role),
            {"id": written[start, target], "version": 1},
            target,
            **reason,
        )
        outcomes[start, target] = response.status_code

    assert outcomes == {
        (start, target): expected_status(role, start, target) for start, target in cells
    }
    for (start, target), status in outcomes.items():
        stage, moves = stage_of(company, written[start, target])
        changed = status == 200 and start != target
        assert (stage, moves) == ((target, 2) if changed else (start, 1)), (start, target)


async def test_an_allowed_move_answers_the_card_and_is_audited(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    application = _applied(company, job_a, "Ada", "Moved")

    moved = await move(
        api, sign_in("hiring_manager"), {"id": application, "version": 1}, "screening"
    )
    same = await move(
        api, sign_in("hiring_manager"), {"id": application, "version": 2}, "screening"
    )

    assert moved.status_code == 200, moved.text
    card = moved.json()
    assert (card["stage"], card["version"], moved.headers["ETag"]) == ("screening", 2, '"2"')
    assert {move["stage"] for move in card["allowed_moves"]} == {
        "applied",
        "interview",
        "rejected",
        "withdrawn",
    }
    assert (same.status_code, same.json()["version"]) == (200, 2)
    assert fetch_all(
        company.owner_url,
        "SELECT action, actor_user_id, before ->> 'stage', after ->> 'stage' "
        "FROM audit.audit_log WHERE entity_id = %s",
        (application,),
    ) == [("application.moved", cast["hiring_manager"].user_id, "applied", "screening")]


async def test_a_move_needs_the_version_you_read(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    application = _applied(company, job_a, "Ada", "Versions")
    path = f"{RECRUITING}/applications/{application}/move"

    missing = await api.post(path, json={"to_stage": "screening"}, headers=sign_in("hr"))
    stale = await api.post(
        path, json={"to_stage": "screening"}, headers=sign_in("hr") | if_match(7)
    )

    assert (missing.status_code, missing.json()["type"]) == (
        428,
        f"{PROBLEM}precondition-required",
    )
    assert (stale.status_code, stale.json()["type"]) == (412, f"{PROBLEM}precondition-failed")
    assert stage_of(company, application) == ("applied", 1)


@pytest.mark.parametrize(
    ("target", "reasons", "pointer"),
    [
        ("rejected", {}, "/body/reason"),
        ("rejected", {"reason": "personal"}, "/body/reason"),
        ("withdrawn", {"reason": "skills_mismatch"}, "/body/reason"),
        ("rejected", {"reason": "other"}, "/body/note"),
        ("withdrawn", {"reason": "other"}, "/body/note"),
    ],
)
async def test_closing_needs_a_reason_of_its_own_kind_and_other_a_note(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    sign_in: Callable[[str], dict[str, str]],
    target: str,
    reasons: dict[str, str],
    pointer: str,
) -> None:
    application = _applied(company, job_a, "Ada", "Reasons")

    response = await move(api, sign_in("hr"), {"id": application, "version": 1}, target, **reasons)

    assert response.status_code == 422, response.text
    problem = response.json()
    assert problem["type"] == f"{PROBLEM}reason-required"
    assert [error["pointer"] for error in problem["errors"]] == [pointer]
    assert stage_of(company, application) == ("applied", 1)


async def test_a_close_records_its_reason_and_cancels_the_scheduled_interviews(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    application = _applied(company, job_a, "Ada", "Closed", stage="interview")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        interview = add_interview(
            conn,
            application_id=application,
            panel=[employee(cast["panelist"])],
            scheduled_by=cast["hr"].user_id,
        )

    closed = await move(
        api,
        sign_in("hiring_manager"),
        {"id": application, "version": 1},
        "withdrawn",
        reason="other",
        note="Moving abroad.",
    )
    recorded = fetch_all(
        company.owner_url,
        "SELECT withdrawal_reason, closed_note FROM app.applications WHERE id = %s",
        (application,),
    )
    elsewhere = await move(api, sign_in("hiring_manager"), closed.json(), "screening")
    back = await move(api, sign_in("hiring_manager"), closed.json(), "interview")

    assert closed.status_code == 200, closed.text
    assert (closed.json()["stage"], closed.json()["closed_from_stage"]) == (
        "withdrawn",
        "interview",
    )
    assert recorded == [("other", "Moving abroad.")]
    assert fetch_all(
        company.owner_url,
        "SELECT status, cancel_reason, version FROM app.interviews WHERE id = %s",
        (interview,),
    ) == [("cancelled", "The application was closed.", 2)]
    assert fetch_all(
        company.owner_url,
        "SELECT topic FROM app.domain_events WHERE aggregate_id = %s",
        (interview,),
    ) == [("interview.cancelled",)]
    assert elsewhere.status_code == 409
    assert elsewhere.json()["detail"] == "Reopen it to interview, where it was closed."
    assert back.status_code == 200, back.text
    assert (back.json()["stage"], back.json()["closed_from_stage"]) == ("interview", None)
    assert fetch_all(
        company.owner_url,
        "SELECT withdrawal_reason, closed_note FROM app.applications WHERE id = %s",
        (application,),
    ) == [(None, None)]


async def test_leaving_offer_waits_for_its_live_offer_to_be_withdrawn(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    application = _applied(company, job_a, "Ada", "Offered", stage="offer")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        add_offer(
            conn,
            application_id=application,
            template_id=add_offer_template(conn),
            created_by=cast["hr"].user_id,
        )

    back = await move(api, sign_in("hr"), {"id": application, "version": 1}, "interview")
    closed = await move(
        api, sign_in("hr"), {"id": application, "version": 1}, "rejected", reason="duplicate"
    )

    assert (back.status_code, back.json()["type"]) == (409, f"{PROBLEM}offer-live")
    assert back.json()["detail"] == "Withdraw the offer first."
    assert (closed.status_code, closed.json()["type"]) == (409, f"{PROBLEM}offer-live")


async def test_a_panelist_who_manages_sees_the_application_but_may_not_move_it(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    application = _applied(company, job_a, "Ada", "Paneled", stage="screening")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        add_interview(
            conn,
            application_id=application,
            panel=[employee(cast["other_manager"])],
            scheduled_by=cast["hr"].user_id,
        )

    read = await api.get(
        f"{RECRUITING}/applications/{application}", headers=sign_in("other_manager")
    )
    moved = await move(
        api, sign_in("other_manager"), {"id": application, "version": 1}, "interview"
    )

    assert read.status_code == 200, read.text
    assert read.json()["allowed_moves"] == []
    assert (moved.status_code, moved.json()["type"]) == (403, f"{PROBLEM}forbidden")


async def test_the_board_shows_every_application_by_stage_and_offers_only_to_hr(
    api: httpx.AsyncClient,
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    applied = _applied(company, job_a, "Ada", "Board")
    offered = _applied(company, job_a, "Bea", "Board", stage="offer")
    rejected = _applied(company, job_a, "Cy", "Board", stage="rejected")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        add_offer(
            conn,
            application_id=offered,
            template_id=add_offer_template(conn),
            created_by=cast["hr"].user_id,
        )
        add_interview(
            conn,
            application_id=applied,
            panel=[employee(cast["panelist"])],
            scheduled_by=cast["hr"].user_id,
        )

    hr = await api.get(f"{RECRUITING}/requisitions/{job_a}/pipeline", headers=sign_in("hr"))
    manager = await api.get(
        f"{RECRUITING}/requisitions/{job_a}/pipeline", headers=sign_in("hiring_manager")
    )
    other = await api.get(
        f"{RECRUITING}/requisitions/{job_a}/pipeline", headers=sign_in("other_manager")
    )
    priya = await api.get(
        f"{RECRUITING}/requisitions/{job_a}/pipeline", headers=sign_in("panelist")
    )

    assert hr.status_code == 200, hr.text
    board = hr.json()
    assert [column["stage"] for column in board["columns"]] == [
        "applied",
        "screening",
        "interview",
        "offer",
        "hired",
    ]
    by_stage = {column["stage"]: column["applications"] for column in board["columns"]}
    assert [card["id"] for card in by_stage["applied"]] == [str(applied)]
    assert [card["id"] for card in board["closed"]] == [str(rejected)]
    (offer_card,) = by_stage["offer"]
    assert offer_card["offer_status"] == "draft"
    assert by_stage["applied"][0]["next_interview_at"] is not None
    assert board["requisition"]["stage_counts"] == {
        "applied": 1,
        "screening": 0,
        "interview": 0,
        "offer": 1,
        "hired": 0,
        "rejected": 1,
        "withdrawn": 0,
    }
    manager_offer = next(
        card
        for column in manager.json()["columns"]
        for card in column["applications"]
        if card["id"] == str(offered)
    )
    assert manager_offer["offer_status"] is None
    assert other.status_code == 404
    assert priya.status_code == 403


async def test_the_hire_locks_an_accepted_offer_and_counts_the_hire(
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    people: dict[Persona, Principal],
) -> None:
    first = _applied(company, job_a, "Ada", "Hired", stage="offer")
    second = _applied(company, job_a, "Bea", "Hired", stage="offer")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        template = add_offer_template(conn)
        for application in (first, second):
            offer = add_offer(
                conn,
                application_id=application,
                template_id=template,
                created_by=cast["hr"].user_id,
            )
            conn.execute(
                "UPDATE app.offers SET status = 'sent', sent_at = now() WHERE id = %s", (offer,)
            )
            conn.execute(
                "UPDATE app.offers SET status = 'accepted', decided_at = now() WHERE id = %s",
                (offer,),
            )
    joiners = hired_people(company, 2)
    meera = user_context(people[Persona.MEERA])

    async with sessions_on(company.app_url) as sessions:
        async with transaction(sessions, meera) as session:
            accepted = await offers.accepted_offer(session, first)
            target = await pipeline.lock_for_hire(session, first, frozenset({1}))
            counted = await pipeline.record_hire(session, target, employee_id=joiners[0])
            after = await applications.get_application(session, people[Persona.MEERA], first)
            open_jobs = await requisitions.unfinished_requisitions(
                session, employee(cast["hiring_manager"])
            )
        assert (target.offer.id, target.candidate.id) == (
            accepted.id,
            target.application.candidate_id,
        )
        assert (counted.hired_count, counted.status) == (1, "open")
        assert (after.stage, after.employee_id, after.allowed_moves) == (
            ApplicationStage.HIRED,
            joiners[0],
            [],
        )
        assert open_jobs >= 1
        async with transaction(sessions, meera) as session:
            with pytest.raises(AlreadyHired):
                await pipeline.lock_for_hire(session, first, frozenset({99}))
        async with transaction(sessions, meera) as session:
            with pytest.raises(PreconditionFailed):
                await pipeline.lock_for_hire(session, second, frozenset({99}))
        async with transaction(sessions, meera) as session:
            target = await pipeline.lock_for_hire(session, second, frozenset({1}))
            filled = await pipeline.record_hire(session, target, employee_id=joiners[1])
        async with transaction(sessions, meera) as session:
            with pytest.raises(OfferNotAccepted):
                await offers.accepted_offer(session, _applied(company, job_a, "Cy", "Hired"))

    assert (filled.hired_count, filled.status, filled.closed_reason) == (2, "closed", "filled")
    assert fetch_all(
        company.owner_url,
        "SELECT stage, hired_at IS NOT NULL FROM app.applications WHERE id IN (%s, %s)",
        (first, second),
    ) == [("hired", True), ("hired", True)]


async def test_a_filled_requisition_takes_no_more_hires(
    company: Database,
    job_a: uuid.UUID,
    cast: dict[str, Principal],
    people: dict[Persona, Principal],
) -> None:
    application = _applied(company, job_a, "Ada", "Late", stage="offer")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        offer = add_offer(
            conn,
            application_id=application,
            template_id=add_offer_template(conn),
            created_by=cast["hr"].user_id,
        )
        conn.execute(
            "UPDATE app.offers SET status = 'sent', sent_at = now() WHERE id = %s", (offer,)
        )
        conn.execute(
            "UPDATE app.offers SET status = 'accepted', decided_at = now() WHERE id = %s", (offer,)
        )
        conn.execute("UPDATE app.requisitions SET hired_count = openings WHERE id = %s", (job_a,))

    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, user_context(people[Persona.MEERA])) as session,
    ):
        with pytest.raises(RequisitionFilled):
            await pipeline.lock_for_hire(session, application, frozenset({1}))


def _applied(
    company: Database, job: uuid.UUID, first_name: str, last_name: str, stage: str = "applied"
) -> uuid.UUID:
    """Write an application to `job` at `stage`, for a new candidate."""
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        candidate = add_candidate(conn, first_name, last_name)
        return add_application(conn, requisition_id=job, candidate_id=candidate, stage=stage)


async def test_a_hiring_manager_gets_404_on_everything_of_another_managers_job(
    api: httpx.AsyncClient,
    company: Database,
    cast: dict[str, Principal],
    sign_in: Callable[[str], dict[str, str]],
) -> None:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        job_b = add_requisition(
            conn,
            hiring_manager_id=employee(cast["other_manager"]),
            created_by=cast["hr"].user_id,
            title="Job B",
        )
    application = _applied(company, job_b, "Bea", "JobB", stage="interview")
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        interview = add_interview(
            conn,
            application_id=application,
            panel=[employee(cast["panelist"])],
            scheduled_by=cast["hr"].user_id,
        )
    reads = [
        f"{RECRUITING}/requisitions/{job_b}",
        f"{RECRUITING}/requisitions/{job_b}/pipeline",
        f"{RECRUITING}/applications/{application}",
        f"{RECRUITING}/applications/{application}/timeline",
        f"{RECRUITING}/applications/{application}/interviews",
        f"{RECRUITING}/applications/{application}/scorecards",
        f"{RECRUITING}/interviews/{interview}",
    ]

    arjun = {
        path: (await api.get(path, headers=sign_in("hiring_manager"))).status_code for path in reads
    }
    theirs = {
        path: (await api.get(path, headers=sign_in("other_manager"))).status_code for path in reads
    }

    assert arjun == dict.fromkeys(reads, 404)
    assert theirs == dict.fromkeys(reads, 200)


async def test_every_recruiting_event_reaches_the_people_it_concerns(
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    await every_recruiting_event(api, as_, company.owner_url, people)

    await jobs.relay().drain()
    await jobs.work()

    reached = dict(
        fetch_all(
            company.owner_url,
            "SELECT e.topic, count(n.id) FROM app.domain_events e "
            "LEFT JOIN app.notifications n ON n.event_id = e.id "
            "WHERE e.topic = ANY(%s) GROUP BY e.topic",
            ([topic.value for topic in RECRUITING_TOPICS],),
        )
    )
    assert set(reached) == {topic.value for topic in RECRUITING_TOPICS}
    assert all(count >= 1 for count in reached.values()), reached
    assert fetch_all(
        company.owner_url,
        "SELECT kind, to_address FROM app.email_outbox WHERE to_address = %s ORDER BY id",
        ("every.event@example.com",),
    ) == [
        ("application.received", "every.event@example.com"),
        ("interview.scheduled", "every.event@example.com"),
        ("interview.scheduled", "every.event@example.com"),
        ("interview.cancelled", "every.event@example.com"),
        ("offer.sent", "every.event@example.com"),
    ]
