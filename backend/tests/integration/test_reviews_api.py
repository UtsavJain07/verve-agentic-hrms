"""Review cycles and reviews: HR runs a cycle; the self review comes first, then the reviewer's."""

from typing import Any, Final

import httpx
import psycopg
from fastapi import FastAPI

from testkit import bearer, sign_in_as
from testkit.databases import Database, fetch_all
from testkit.people import someone
from testkit.rls import persona_principals
from testkit.talent import TalentRows, one, talent_rows
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

PERFORMANCE: Final = "/api/v1/performance"
PROBLEM: Final = "urn:verve:problem:"
SELF: Final = {"rating": 4, "text": "Shipped the release and mentored a new colleague."}
MANAGER: Final = {"rating": 3, "text": "A solid half; the next step is owning a larger area."}


def seeded(company: Database) -> TalentRows:
    return talent_rows(company.owner_url, persona_principals(company.owner_url))


def person(company: Database, employee_id: object) -> Principal:
    """Anyone still here, by employee id."""
    return someone(company.owner_url, "e.id = %s", (employee_id,))


def events(company: Database, topic: str) -> list[dict[str, Any]]:
    return [
        payload
        for (payload,) in fetch_all(
            company.owner_url,
            "SELECT payload FROM app.domain_events WHERE topic = %s ORDER BY occurred_at",
            (topic,),
        )
    ]


async def every_review(
    api: httpx.AsyncClient, headers: dict[str, str], cycle: object, **params: Any
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    while True:
        query = params | ({"cursor": cursor} if cursor else {})
        page = await api.get(f"{PERFORMANCE}/cycles/{cycle}/reviews", headers=headers, params=query)
        assert page.status_code == 200, page.text
        items += page.json()["items"]
        cursor = page.json()["next_cursor"]
        if cursor is None:
            return items


async def test_hr_runs_a_cycle_from_draft_through_active_to_closed(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    dates = {"self_due": "2027-06-01", "manager_due": "2027-06-15"}

    created = await api.post(
        f"{PERFORMANCE}/cycles", headers=hr, json={"kind": "h1", "year": 2027} | dates
    )
    url = f"{PERFORMANCE}/cycles/{created.json()['id']}"
    renamed = await api.patch(
        url,
        headers=hr | {"If-Match": created.headers["etag"]},
        json={"name": "First half 2027", "manager_due": "2027-06-20"},
    )
    activated = await api.post(f"{url}/activate", headers=hr)
    late_dates = await api.patch(
        url, headers=hr | {"If-Match": activated.headers["etag"]}, json={"self_due": "2027-06-05"}
    )
    again = await api.post(f"{url}/activate", headers=hr)
    closed = await api.post(f"{url}/close", headers=hr)
    closed_again = await api.post(f"{url}/close", headers=hr)

    assert created.status_code == 201, created.text
    assert (created.json()["name"], created.json()["status"]) == ("H1 2027", "draft")
    assert (created.json()["starts_on"], created.json()["ends_on"]) == ("2027-01-01", "2027-06-30")
    assert (renamed.json()["name"], renamed.json()["manager_due"]) == (
        "First half 2027",
        "2027-06-20",
    )
    assert (activated.status_code, activated.json()["status"]) == (200, "active")
    reviews = fetch_all(
        company.owner_url,
        "SELECT r.reviewer_id IS NOT DISTINCT FROM e.manager_id, r.status FROM app.reviews r "
        "JOIN app.employees e ON e.id = r.employee_id WHERE r.cycle_id = %s",
        (created.json()["id"],),
    )
    expected = one(
        company.owner_url,
        "SELECT count(*) FROM app.employees WHERE status = 'active' AND join_date <= '2027-06-30'",
    )
    assert len(reviews) == expected
    assert set(reviews) == {(True, "self_pending")}
    ((after,),) = fetch_all(
        company.owner_url,
        "SELECT after FROM audit.audit_log WHERE action = 'review_cycle.activated'",
    )
    assert after == {"status": "active", "reviews": expected}
    for refused in (late_dates, again, closed_again):
        assert (refused.status_code, refused.json()["type"]) == (409, f"{PROBLEM}cycle-state")
    assert (closed.status_code, closed.json()["status"]) == (200, "closed")
    assert closed.json()["closed_at"] is not None


async def test_a_cycle_needs_its_dates_in_order_one_per_half_and_hr_to_run_it(
    api: httpx.AsyncClient,
) -> None:
    hr = await sign_in_as(api, "meera")
    half = {"kind": "h1", "year": 2027}

    early = await api.post(
        f"{PERFORMANCE}/cycles",
        headers=hr,
        json=half | {"self_due": "2026-12-31", "manager_due": "2027-06-15"},
    )
    backwards = await api.post(
        f"{PERFORMANCE}/cycles",
        headers=hr,
        json=half | {"self_due": "2027-06-15", "manager_due": "2027-06-01"},
    )
    taken = await api.post(
        f"{PERFORMANCE}/cycles",
        headers=hr,
        json={"kind": "h2", "year": 2026, "self_due": "2026-11-13", "manager_due": "2026-11-27"},
    )
    by_a_manager = await api.post(
        f"{PERFORMANCE}/cycles",
        headers=await sign_in_as(api, "arjun"),
        json=half | {"self_due": "2027-06-01", "manager_due": "2027-06-15"},
    )

    assert (early.status_code, early.json()["errors"][0]["pointer"]) == (422, "/body/self_due")
    assert backwards.json()["errors"][0]["pointer"] == "/body/manager_due"
    assert (taken.status_code, taken.json()["type"]) == (409, f"{PROBLEM}conflict")
    assert by_a_manager.status_code == 403


async def test_the_self_review_comes_first_and_the_reviewer_completes_the_review(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    priya, arjun = await sign_in_as(api, "priya"), await sign_in_as(api, "arjun")
    arjuns_manager = one(
        company.owner_url,
        "SELECT manager_id FROM app.employees WHERE id = %s",
        (people[Persona.ARJUN].employee_id,),
    )
    manager = bearer(company_app, person(company, arjuns_manager))

    # Arjun's own review: the self review is still to come.
    too_soon = await api.post(
        f"{PERFORMANCE}/reviews/{rows.arjun_review}/manager", headers=manager, json=MANAGER
    )
    not_priyas = await api.post(
        f"{PERFORMANCE}/reviews/{rows.arjun_review}/self", headers=priya, json=SELF
    )
    submitted = await api.post(
        f"{PERFORMANCE}/reviews/{rows.arjun_review}/self", headers=arjun, json=SELF
    )
    twice = await api.post(
        f"{PERFORMANCE}/reviews/{rows.arjun_review}/self", headers=arjun, json=SELF
    )
    # Priya's review waits for Arjun.
    own_review = await api.post(
        f"{PERFORMANCE}/reviews/{rows.priya_review}/manager", headers=priya, json=MANAGER
    )
    by_hr = await api.post(
        f"{PERFORMANCE}/reviews/{rows.priya_review}/manager",
        headers=await sign_in_as(api, "meera"),
        json=MANAGER,
    )
    completed = await api.post(
        f"{PERFORMANCE}/reviews/{rows.priya_review}/manager", headers=arjun, json=MANAGER
    )
    completed_again = await api.post(
        f"{PERFORMANCE}/reviews/{rows.priya_review}/manager", headers=arjun, json=MANAGER
    )
    seen_by_priya = await api.get(f"{PERFORMANCE}/reviews/{rows.priya_review}", headers=priya)

    assert (too_soon.status_code, too_soon.json()["type"]) == (409, f"{PROBLEM}review-state")
    assert not_priyas.status_code == 404
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert (body["status"], body["self_rating"], body["can_submit_self"]) == (
        "manager_pending",
        4,
        False,
    )
    assert (twice.status_code, twice.json()["type"]) == (409, f"{PROBLEM}review-state")
    for refused in (own_review, by_hr):
        assert (refused.status_code, refused.json()["type"]) == (403, f"{PROBLEM}not-your-review")
    assert completed.status_code == 200, completed.text
    assert (completed.json()["status"], completed.json()["manager_rating"]) == ("completed", 3)
    assert completed_again.json()["type"] == f"{PROBLEM}review-state"
    assert seen_by_priya.json()["manager_text"] == MANAGER["text"]
    assert seen_by_priya.headers["etag"] == completed.headers["etag"]
    (self_event,) = events(company, "review.self_submitted")
    assert (self_event["employee_name"], self_event["reviewer_id"]) == (
        "Arjun Mehta",
        str(arjuns_manager),
    )
    assert self_event["cycle_name"] == "H2 2026"
    (completed_event,) = events(company, "review.completed")
    assert (completed_event["employee_name"], completed_event["completed_by_name"]) == (
        "Priya Nair",
        "Arjun Mehta",
    )
    audited = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = ANY(%s) ORDER BY seq",
        ([rows.arjun_review, rows.priya_review],),
    )
    assert audited == [("review.self_submitted",), ("review.completed",)]


async def test_hr_completes_reviews_without_a_reviewer_or_whose_reviewer_left(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    rows = seeded(company)
    top = one(
        company.owner_url, "SELECT employee_id FROM app.reviews WHERE id = %s", (rows.top_review,)
    )
    # Someone else's reviewer leaves while the review waits.
    left = one(company.owner_url, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1")
    orphan = one(
        company.owner_url,
        "SELECT id FROM app.reviews WHERE cycle_id = %s AND status = 'manager_pending' "
        "AND reviewer_id IS NOT NULL AND id <> %s ORDER BY id LIMIT 1",
        (rows.active_cycle, rows.priya_review),
    )
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute("UPDATE app.reviews SET reviewer_id = %s WHERE id = %s", (left, orphan))
    hr = await sign_in_as(api, "meera")
    top_person = bearer(company_app, person(company, top))
    status = one(
        company.owner_url, "SELECT status FROM app.reviews WHERE id = %s", (rows.top_review,)
    )
    if status == "self_pending":
        await api.post(
            f"{PERFORMANCE}/reviews/{rows.top_review}/self", headers=top_person, json=SELF
        )

    waiting = await every_review(api, hr, rows.active_cycle, scope="to_write")
    for_the_top = await api.post(
        f"{PERFORMANCE}/reviews/{rows.top_review}/manager", headers=hr, json=MANAGER
    )
    for_the_orphan = await api.post(
        f"{PERFORMANCE}/reviews/{orphan}/manager", headers=hr, json=MANAGER
    )

    assert {str(rows.top_review), str(orphan)} <= {review["id"] for review in waiting}
    assert all(review["can_submit_manager"] for review in waiting)
    assert (for_the_top.status_code, for_the_orphan.status_code) == (200, 200)
    assert for_the_top.json()["reviewer"] is None
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    completed_by = fetch_all(
        company.owner_url,
        "SELECT DISTINCT completed_by FROM app.reviews WHERE id = ANY(%s)",
        ([rows.top_review, orphan],),
    )
    assert completed_by == [(meera.user_id,)]
    assert {event["completed_by_name"] for event in events(company, "review.completed")} == {
        "Meera Iyer"
    }


async def test_a_closed_cycle_takes_no_reviews(api: httpx.AsyncClient, company: Database) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    closed_review = one(
        company.owner_url,
        "SELECT id FROM app.reviews WHERE cycle_id = %s AND employee_id = %s",
        (rows.closed_cycle, people[Persona.PRIYA].employee_id),
    )

    response = await api.post(
        f"{PERFORMANCE}/reviews/{closed_review}/self",
        headers=await sign_in_as(api, "priya"),
        json=SELF,
    )
    read = await api.get(
        f"{PERFORMANCE}/reviews/{closed_review}", headers=await sign_in_as(api, "priya")
    )

    assert (response.status_code, response.json()["type"]) == (409, f"{PROBLEM}cycle-state")
    assert (read.json()["status"], read.json()["can_submit_self"]) == ("completed", False)


async def test_reviews_are_listed_by_name_in_the_scope_asked_for(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = seeded(company)
    people = persona_principals(company.owner_url)
    arjun_id = people[Persona.ARJUN].employee_id
    arjun, priya = await sign_in_as(api, "arjun"), await sign_in_as(api, "priya")

    mine = await every_review(api, arjun, rows.active_cycle)
    to_write = await every_review(api, arjun, rows.active_cycle, scope="to_write")
    team = await every_review(api, arjun, rows.active_cycle, scope="team", limit=3)
    all_for_priya = await every_review(api, priya, rows.active_cycle, scope="all")
    everyone = await every_review(
        api, await sign_in_as(api, "meera"), rows.active_cycle, scope="all", limit=40
    )
    unknown = await api.get(
        f"{PERFORMANCE}/cycles/00000000-0000-7000-8000-000000000000/reviews", headers=arjun
    )

    assert [review["id"] for review in mine] == [str(rows.arjun_review)]
    assert {review["id"] for review in to_write} == {
        str(review_id)
        for (review_id,) in fetch_all(
            company.owner_url,
            "SELECT id FROM app.reviews WHERE cycle_id = %s AND reviewer_id = %s "
            "AND status = 'manager_pending'",
            (rows.active_cycle, arjun_id),
        )
    }
    assert str(rows.priya_review) in {review["id"] for review in to_write}
    assert len(team) == one(
        company.owner_url,
        "SELECT count(*) FROM app.reviews WHERE cycle_id = %s AND employee_id IN "
        "(SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = %s AND depth > 0)",
        (rows.active_cycle, arjun_id),
    )
    assert [review["id"] for review in all_for_priya] == [str(rows.priya_review)]
    assert len(everyone) == one(
        company.owner_url,
        "SELECT count(*) FROM app.reviews WHERE cycle_id = %s",
        (rows.active_cycle,),
    )
    by_name = fetch_all(
        company.owner_url,
        "SELECT r.id::text FROM app.reviews r JOIN app.employees e ON e.id = r.employee_id "
        "WHERE r.cycle_id = %s ORDER BY lower(e.first_name || ' ' || e.last_name), r.id",
        (rows.active_cycle,),
    )
    assert [review["id"] for review in everyone] == [review_id for (review_id,) in by_name]
    assert unknown.status_code == 404
