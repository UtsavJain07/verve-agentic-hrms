"""Announcements: drafts, publishing now or later, the one pinned post, reactions and audiences."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.people import someone
from testkit.rls import persona_principals
from testkit.talent import TalentRows, one, talent_rows
from verve.core.security import Principal
from verve.jobs import schedules
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

ANNOUNCEMENTS: Final = "/api/v1/announcements"
PROBLEM: Final = "urn:verve:problem:"
NOBODY: Final = "00000000-0000-7000-8000-000000000000"
POST: Final = {"title": "Quarterly town hall", "body_md": "Join us on **Thursday** at 4 pm."}
KINDS: Final = ["thumbs_up", "heart", "party", "clap", "bulb"]
# The day after the anchor, 10:00 in the company's time zone.
TOMORROW_AT_TEN: Final = datetime(2026, 10, 27, 4, 30, tzinfo=UTC)
# Everyone who reads posts only as their audience: editors see every published post.
READER: Final = "u.role IN ('employee', 'manager') AND "


def seeded(company: Database) -> TalentRows:
    return talent_rows(company.owner_url, persona_principals(company.owner_url))


def engineering(company: Database) -> Any:
    return one(company.owner_url, "SELECT id FROM app.departments WHERE code = 'ENG'")


def events_of(company: Database, post: object) -> list[dict[str, Any]]:
    return [
        payload
        for (payload,) in fetch_all(
            company.owner_url,
            "SELECT payload FROM app.domain_events "
            "WHERE topic = 'announcement.published' AND aggregate_id = %s",
            (post,),
        )
    ]


def stored(company: Database, post: object) -> tuple[Any, ...]:
    """The post's status, pin, schedule, publication and notification times, as stored."""
    (row,) = fetch_all(
        company.owner_url,
        "SELECT status, pinned, publish_at, published_at, notified_at FROM app.announcements "
        "WHERE id = %s",
        (post,),
    )
    return row


def tally(counts: list[dict[str, Any]], kind: str) -> tuple[int, bool]:
    """How many reacted with `kind`, and whether the caller did."""
    return next(((c["count"], c["mine"]) for c in counts if c["kind"] == kind), (0, False))


def ids(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


async def test_editors_write_drafts_that_only_editors_and_the_author_see(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    created = await api.post(ANNOUNCEMENTS, headers=as_(Persona.MEERA), json=POST)
    by_admin = await api.post(ANNOUNCEMENTS, headers=as_(Persona.KABIR), json=POST)
    by_manager = await api.post(ANNOUNCEMENTS, headers=as_(Persona.ARJUN), json=POST)
    post = created.json()

    drafts = await api.get(ANNOUNCEMENTS, headers=as_(Persona.KABIR), params={"status": "draft"})
    hidden = await api.get(f"{ANNOUNCEMENTS}/{post['id']}", headers=as_(Persona.PRIYA))
    editors_only = [
        await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA), params={"status": status})
        for status in ("draft", "scheduled", "archived")
    ]

    assert created.status_code == 201, created.text
    assert (post["status"], post["pinned"], post["priority"], post["audience"]) == (
        "draft",
        False,
        "normal",
        "everyone",
    )
    assert (post["publish_at"], post["published_at"], post["reactions"]) == (None, None, [])
    assert post["author"]["id"] == str(people[Persona.MEERA].employee_id)
    assert created.headers["etag"] == '"1"'
    assert by_admin.status_code == 201, by_admin.text
    assert (by_manager.status_code, by_manager.json()["type"]) == (403, f"{PROBLEM}forbidden")
    assert {post["id"], by_admin.json()["id"]} <= set(ids(drafts))
    assert hidden.status_code == 404
    assert [refused.status_code for refused in editors_only] == [403, 403, 403]
    ((after,),) = fetch_all(
        company.owner_url,
        "SELECT after FROM audit.audit_log WHERE action = 'announcement.created' "
        "AND entity_id = %s",
        (post["id"],),
    )
    assert (after["title"], after["status"], after["pinned"]) == (POST["title"], "draft", False)
    assert "body_md" not in after


async def test_an_audience_names_departments_or_offices_that_exist(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    meera = as_(Persona.MEERA)
    department = str(engineering(company))

    unknown = await api.post(
        ANNOUNCEMENTS,
        headers=meera,
        json=POST | {"audience": "departments", "audience_ids": [NOBODY]},
    )
    nowhere = await api.post(ANNOUNCEMENTS, headers=meera, json=POST | {"audience": "locations"})
    ids_for_everyone = await api.post(
        ANNOUNCEMENTS, headers=meera, json=POST | {"audience_ids": [department]}
    )
    for_engineering = await api.post(
        ANNOUNCEMENTS,
        headers=meera,
        json=POST | {"audience": "departments", "audience_ids": [department]},
    )

    assert (unknown.status_code, unknown.json()["type"]) == (422, f"{PROBLEM}audience-invalid")
    assert unknown.json()["errors"][0]["pointer"] == "/body/audience_ids"
    assert (nowhere.status_code, ids_for_everyone.status_code) == (422, 422)
    assert for_engineering.status_code == 201, for_engineering.text
    assert for_engineering.json()["audience_names"] == [
        one(company.owner_url, "SELECT name FROM app.departments WHERE code = 'ENG'")
    ]


async def test_an_important_post_published_now_notifies_its_audience_once(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    department = engineering(company)
    meera = as_(Persona.MEERA)
    important = POST | {
        "priority": "important",
        "audience": "departments",
        "audience_ids": [str(department)],
    }
    draft = (await api.post(ANNOUNCEMENTS, headers=meera, json=important)).json()
    normal = (await api.post(ANNOUNCEMENTS, headers=meera, json=POST)).json()

    published = await api.post(f"{ANNOUNCEMENTS}/{draft['id']}/publish", headers=meera, json={})
    again = await api.post(f"{ANNOUNCEMENTS}/{draft['id']}/publish", headers=meera, json={})
    quiet = await api.post(f"{ANNOUNCEMENTS}/{normal['id']}/publish", headers=meera, json={})
    await jobs.relay().drain()
    await jobs.work()
    feed = await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA))

    assert published.status_code == 200, published.text
    assert (published.json()["status"], published.json()["publish_at"]) == ("published", None)
    assert published.json()["published_at"] is not None
    assert (again.status_code, again.json()["type"]) == (409, f"{PROBLEM}announcement-state")
    assert quiet.status_code == 200, quiet.text
    (event,) = events_of(company, draft["id"])
    assert (event["title"], event["audience"], event["audience_ids"]) == (
        POST["title"],
        "departments",
        [str(department)],
    )
    assert events_of(company, normal["id"]) == []
    assert stored(company, draft["id"])[4] is not None
    readers = {
        user
        for (user,) in fetch_all(
            company.owner_url,
            "SELECT u.id FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
            "WHERE u.is_active AND e.status <> 'exited' AND e.department_id = %s AND u.id <> %s",
            (department, people[Persona.MEERA].user_id),
        )
    }
    notified = fetch_all(
        company.owner_url,
        "SELECT n.user_id, n.kind, n.title FROM app.notifications n "
        "JOIN app.domain_events d ON d.id = n.event_id WHERE d.aggregate_id = %s",
        (draft["id"],),
    )
    assert people[Persona.PRIYA].user_id in readers
    assert sorted(user for user, _, _ in notified) == sorted(readers)
    assert {(kind, title) for _, kind, title in notified} == {
        ("announcement.published", f"Important: {POST['title']}")
    }
    # The newest posts come right after the pinned one.
    assert ids(feed)[1:3] == [normal["id"], draft["id"]]


async def test_a_scheduled_post_goes_out_when_the_publisher_runs_and_takes_the_pin(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    rows = seeded(company)
    meera = as_(Persona.MEERA)
    draft = (
        await api.post(ANNOUNCEMENTS, headers=meera, json=POST | {"priority": "important"})
    ).json()
    url = f"{ANNOUNCEMENTS}/{draft['id']}/publish"

    too_soon = await api.post(url, headers=meera, json={"publish_at": "2026-10-26T10:00:30+05:30"})
    scheduled = await api.post(
        url, headers=meera, json={"publish_at": "2026-10-27T10:00:00+05:30", "pinned": True}
    )
    queue = await api.get(ANNOUNCEMENTS, headers=meera, params={"status": "scheduled"})
    before = await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA))
    told_before = events_of(company, draft["id"])
    early = await schedules.publish_announcements(
        jobs.deps, datetime(2026, 10, 27, 4, 29, tzinfo=UTC)
    )
    due = await schedules.publish_announcements(jobs.deps, TOMORROW_AT_TEN)
    again = await schedules.publish_announcements(jobs.deps, TOMORROW_AT_TEN)
    after = await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA))
    later = await schedules.publish_announcements(
        jobs.deps, datetime(2026, 10, 29, 5, 0, tzinfo=UTC)
    )

    assert (too_soon.status_code, too_soon.json()["type"]) == (422, f"{PROBLEM}publish-in-past")
    assert too_soon.json()["errors"][0]["pointer"] == "/body/publish_at"
    assert scheduled.status_code == 200, scheduled.text
    assert (scheduled.json()["status"], scheduled.json()["pinned"]) == ("scheduled", True)
    assert ids(queue) == [draft["id"], str(rows.scheduled_post)]
    assert told_before == []
    # Until it goes out, the pin stays where it was.
    assert ids(before)[0] == str(rows.pinned_post)
    assert draft["id"] not in ids(before)
    assert (early, due, again, later) == (0, 1, 0, 1)
    assert ids(after)[0] == draft["id"]
    assert after.json()["items"][0]["pinned"] is True
    assert not any(item["pinned"] for item in after.json()["items"][1:])
    assert stored(company, draft["id"]) == (
        "published",
        True,
        TOMORROW_AT_TEN,
        TOMORROW_AT_TEN,
        TOMORROW_AT_TEN,
    )
    assert len(events_of(company, draft["id"])) == 1
    assert stored(company, rows.scheduled_post)[:2] == ("published", False)
    assert fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log "
        "WHERE action = 'announcement.updated' AND entity_id = %s",
        (rows.pinned_post,),
    ) == [({"pinned": True}, {"pinned": False})]


async def test_publishing_early_drops_the_schedule(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    rows = seeded(company)

    published = await api.post(
        f"{ANNOUNCEMENTS}/{rows.scheduled_post}/publish", headers=as_(Persona.MEERA), json={}
    )

    assert published.status_code == 200, published.text
    assert (published.json()["status"], published.json()["publish_at"]) == ("published", None)
    assert stored(company, rows.scheduled_post)[:3] == ("published", False, None)


async def test_pinning_a_post_unpins_the_last_one_and_a_published_post_keeps_its_audience(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    rows = seeded(company)
    meera = as_(Persona.MEERA)
    url = f"{ANNOUNCEMENTS}/{rows.department_post}"
    read = await api.get(url, headers=meera)
    version = {"If-Match": read.headers["etag"]}
    retitled = "New laptops for the Engineering team"

    unversioned = await api.patch(url, headers=meera, json={"pinned": True})
    louder = await api.patch(url, headers=meera | version, json={"priority": "important"})
    wider = await api.patch(
        url, headers=meera | version, json={"audience": "everyone", "audience_ids": []}
    )
    pinned = await api.patch(url, headers=meera | version, json={"pinned": True, "title": retitled})
    stale = await api.patch(url, headers=meera | version, json={"title": "Another title"})
    a_draft = await api.patch(
        f"{ANNOUNCEMENTS}/{rows.draft_post}",
        headers=meera | {"If-Match": '"1"'},
        json={"pinned": True},
    )
    old = await api.get(f"{ANNOUNCEMENTS}/{rows.pinned_post}", headers=meera)
    feed = await api.get(ANNOUNCEMENTS, headers=meera)

    assert unversioned.status_code == 428
    for refused in (louder, wider, a_draft):
        assert (refused.status_code, refused.json()["type"]) == (
            409,
            f"{PROBLEM}announcement-state",
        )
    assert pinned.status_code == 200, pinned.text
    assert (pinned.json()["pinned"], pinned.json()["title"]) == (True, retitled)
    assert stale.status_code == 412
    assert old.json()["pinned"] is False
    assert ids(feed)[0] == str(rows.department_post)
    assert fetch_all(
        company.owner_url,
        "SELECT entity_id, before, after FROM audit.audit_log "
        "WHERE action = 'announcement.updated' ORDER BY seq",
    ) == [
        (rows.pinned_post, {"pinned": True}, {"pinned": False}),
        (
            rows.department_post,
            {"pinned": False, "title": read.json()["title"]},
            {"pinned": True, "title": retitled},
        ),
    ]


async def test_drafts_are_deleted_and_posts_that_went_out_are_archived(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    rows = seeded(company)
    meera = as_(Persona.MEERA)
    pinned = f"{ANNOUNCEMENTS}/{rows.pinned_post}"

    not_a_draft = await api.delete(pinned, headers=meera)
    deleted = await api.delete(f"{ANNOUNCEMENTS}/{rows.draft_post}", headers=meera)
    gone = await api.get(f"{ANNOUNCEMENTS}/{rows.draft_post}", headers=meera)
    by_employee = await api.delete(f"{ANNOUNCEMENTS}/{rows.draft_post}", headers=as_(Persona.PRIYA))
    archived = await api.post(f"{pinned}/archive", headers=meera)
    twice = await api.post(f"{pinned}/archive", headers=meera)
    late_change = await api.patch(
        pinned, headers=meera | {"If-Match": archived.headers["etag"]}, json={"title": "Too late"}
    )
    hidden = await api.get(pinned, headers=as_(Persona.PRIYA))
    feed = await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA))
    shelf = await api.get(ANNOUNCEMENTS, headers=meera, params={"status": "archived"})

    assert deleted.status_code == 204, deleted.text
    assert gone.status_code == 404
    assert by_employee.status_code == 403
    assert archived.status_code == 200, archived.text
    assert (archived.json()["status"], archived.json()["pinned"]) == ("archived", False)
    for refused in (not_a_draft, twice, late_change):
        assert (refused.status_code, refused.json()["type"]) == (
            409,
            f"{PROBLEM}announcement-state",
        )
    assert hidden.status_code == 404
    assert str(rows.pinned_post) not in ids(feed)
    assert not any(item["pinned"] for item in feed.json()["items"])
    assert ids(shelf) == [str(rows.pinned_post)]
    assert fetch_all(
        company.owner_url,
        "SELECT action, entity_id FROM audit.audit_log "
        "WHERE action IN ('announcement.deleted', 'announcement.archived') ORDER BY seq",
    ) == [("announcement.deleted", rows.draft_post), ("announcement.archived", rows.pinned_post)]


async def test_the_feed_shows_the_pinned_post_then_the_newest_a_page_at_a_time(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    rows = seeded(company)
    expected = [
        str(post)
        for (post,) in fetch_all(
            company.owner_url,
            "SELECT a.id FROM app.announcements a JOIN app.employees e ON e.id = %s "
            "WHERE a.status = 'published' AND (a.audience = 'everyone' "
            "OR (a.audience = 'departments' AND e.department_id = ANY (a.audience_ids)) "
            "OR (a.audience = 'locations' AND e.location_id = ANY (a.audience_ids))) "
            "ORDER BY a.pinned DESC, a.published_at DESC, a.id DESC",
            (people[Persona.PRIYA].employee_id,),
        )
    ]

    seen: list[str] = []
    cursors: list[str] = []
    page = await api.get(ANNOUNCEMENTS, headers=as_(Persona.PRIYA), params={"limit": 2})
    while True:
        seen += ids(page)
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break
        cursors.append(cursor)
        page = await api.get(
            ANNOUNCEMENTS, headers=as_(Persona.PRIYA), params={"limit": 2, "cursor": cursor}
        )
    elsewhere = await api.get(
        ANNOUNCEMENTS,
        headers=as_(Persona.MEERA),
        params={"status": "scheduled", "cursor": cursors[0]},
    )

    assert seen == expected
    assert seen[0] == str(rows.pinned_post)
    assert len(cursors) == (len(expected) - 1) // 2
    assert (elsewhere.status_code, elsewhere.json()["type"]) == (400, f"{PROBLEM}invalid-cursor")


async def test_a_post_for_a_department_or_an_office_reaches_only_its_people(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    rows = seeded(company)
    pune = one(company.owner_url, "SELECT id FROM app.locations WHERE name = 'Pune Office'")
    places = (engineering(company), pune)
    readers = {
        "engineer": someone(
            company.owner_url, READER + "e.department_id = %s AND e.location_id <> %s", places
        ),
        "in pune": someone(
            company.owner_url, READER + "e.department_id <> %s AND e.location_id = %s", places
        ),
        "neither": someone(
            company.owner_url, READER + "e.department_id <> %s AND e.location_id <> %s", places
        ),
    }
    expected = {
        "engineer": {str(rows.department_post)},
        "in pune": {str(rows.location_post)},
        "neither": set(),
    }
    targeted = {str(rows.department_post), str(rows.location_post)}

    for who, reader in readers.items():
        headers = bearer(company_app, reader)
        feed = await api.get(ANNOUNCEMENTS, headers=headers, params={"limit": 50})
        opened = {
            post: (await api.get(f"{ANNOUNCEMENTS}/{post}", headers=headers)).status_code
            for post in targeted
        }

        assert set(ids(feed)) & targeted == expected[who], who
        assert {post for post, status in opened.items() if status == 200} == expected[who], who
        assert set(opened.values()) <= {200, 404}, who


async def test_a_reaction_counts_once_and_only_on_a_published_post_you_see(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    rows = seeded(company)
    priya = as_(Persona.PRIYA)
    heart = f"{ANNOUNCEMENTS}/{rows.pinned_post}/reactions/heart"

    cleared = await api.delete(heart, headers=priya)
    first = await api.put(heart, headers=priya)
    second = await api.put(heart, headers=priya)
    seen_by_arjun = await api.get(f"{ANNOUNCEMENTS}/{rows.pinned_post}", headers=as_(Persona.ARJUN))
    taken_back = await api.delete(heart, headers=priya)
    again = await api.delete(heart, headers=priya)
    on_a_draft = await api.put(
        f"{ANNOUNCEMENTS}/{rows.draft_post}/reactions/heart", headers=as_(Persona.MEERA)
    )
    unseen = await api.put(f"{ANNOUNCEMENTS}/{rows.draft_post}/reactions/heart", headers=priya)
    unknown = await api.put(f"{ANNOUNCEMENTS}/{rows.pinned_post}/reactions/rocket", headers=priya)

    hearts, mine = tally(cleared.json(), "heart")
    assert mine is False
    assert tally(first.json(), "heart") == tally(second.json(), "heart") == (hearts + 1, True)
    assert tally(seen_by_arjun.json()["reactions"], "heart")[0] == hearts + 1
    assert tally(taken_back.json(), "heart") == tally(again.json(), "heart") == (hearts, False)
    kinds = [count["kind"] for count in first.json()]
    assert kinds == sorted(kinds, key=KINDS.index)
    assert (on_a_draft.status_code, on_a_draft.json()["type"]) == (
        409,
        f"{PROBLEM}announcement-state",
    )
    assert (unseen.status_code, unknown.status_code) == (404, 422)
    assert (
        one(
            company.owner_url,
            "SELECT count(*) FROM app.announcement_reactions "
            "WHERE announcement_id = %s AND user_id = %s AND kind = 'heart'",
            (rows.pinned_post, people[Persona.PRIYA].user_id),
        )
        == 0
    )
