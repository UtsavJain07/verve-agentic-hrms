"""Notifications through the API: the inbox, email preferences, the live stream and admin views.

Notifications come from real requests: Priya asks for leave, the consumers deliver the event as
the worker would, and Arjun, Priya's approver, hears of it.
"""

import asyncio
import dataclasses
import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import LogCapture
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs, ask_for_leave, delivered, until
from verve.core.broker import (
    AGENT_RUN_EVENT,
    KNOWLEDGE_PROGRESS_EVENT,
    PAYROLL_PROGRESS_EVENT,
    BrokerEvent,
    PostgresBroker,
    RedisBroker,
)
from verve.core.security import Principal
from verve.jobs import consumers
from verve.modules.events.models import DomainEvent, Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.modules.identity.schemas import Persona
from verve.modules.notifications import messages
from verve.modules.notifications.rules import ExternalEmail

type SignIn = Callable[[Persona], dict[str, str]]

NEXT_MONDAY: Final = date(2026, 11, 2)
PROBLEM: Final = "urn:verve:problem:"
STREAM_SECONDS: Final = 3.0


async def notify_arjun(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs, days: int = 1
) -> list[str]:
    """Have Priya ask for `days` separate days off, and deliver each request to Arjun."""
    event_ids = []
    for day in range(days):
        start = NEXT_MONDAY + timedelta(days=day)
        event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), start)
        await consumers.notify(jobs.deps, uuid.UUID(event_id))
        await consumers.email(jobs.deps, uuid.UUID(event_id))
        event_ids.append(event_id)
    return event_ids


# The inbox


async def test_the_inbox_shows_new_notifications_first_with_the_unread_count(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    await notify_arjun(api, as_, company, jobs, days=2)

    listed = await api.get("/api/v1/notifications", headers=as_(Persona.ARJUN))
    first_page = await api.get(
        "/api/v1/notifications", params={"limit": "1"}, headers=as_(Persona.ARJUN)
    )
    second_page = await api.get(
        "/api/v1/notifications",
        params={"limit": "1", "cursor": first_page.json()["next_cursor"]},
        headers=as_(Persona.ARJUN),
    )
    for_priya = await api.get("/api/v1/notifications", headers=as_(Persona.PRIYA))

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["unread"] == 2
    assert [item["kind"] for item in body["items"]] == ["leave.requested"] * 2
    assert "Tue 3 Nov 2026" in body["items"][0]["body"]
    assert "Mon 2 Nov 2026" in body["items"][1]["body"]
    assert all(item["read_at"] is None for item in body["items"])
    assert body["items"][0]["link"] == "/app/approvals"
    assert [item["id"] for item in first_page.json()["items"] + second_page.json()["items"]] == [
        item["id"] for item in body["items"]
    ]
    assert second_page.json()["next_cursor"] is None
    assert (for_priya.json()["items"], for_priya.json()["unread"]) == ([], 0)


async def test_notifications_are_marked_read_one_by_one_or_all_at_once(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    await notify_arjun(api, as_, company, jobs, days=3)
    listed = await api.get("/api/v1/notifications", headers=as_(Persona.ARJUN))
    newest = listed.json()["items"][0]["id"]

    read = await api.post(f"/api/v1/notifications/{newest}/read", headers=as_(Persona.ARJUN))
    read_again = await api.post(f"/api/v1/notifications/{newest}/read", headers=as_(Persona.ARJUN))
    not_hers = await api.post(f"/api/v1/notifications/{newest}/read", headers=as_(Persona.PRIYA))
    unread = await api.get(
        "/api/v1/notifications", params={"unread": "true"}, headers=as_(Persona.ARJUN)
    )
    all_read = await api.post("/api/v1/notifications/read-all", headers=as_(Persona.ARJUN))
    nothing_left = await api.post("/api/v1/notifications/read-all", headers=as_(Persona.ARJUN))
    after = await api.get("/api/v1/notifications", headers=as_(Persona.ARJUN))

    assert read.status_code == 200, read.text
    assert read.json()["read_at"] is not None
    # Marking it again keeps the first time it was read.
    assert read_again.json()["read_at"] == read.json()["read_at"]
    assert not_hers.status_code == 404
    assert newest not in [item["id"] for item in unread.json()["items"]]
    assert (len(unread.json()["items"]), unread.json()["unread"]) == (2, 2)
    assert all_read.json() == {"marked": 2}
    assert nothing_left.json() == {"marked": 0}
    assert after.json()["unread"] == 0
    assert all(item["read_at"] is not None for item in after.json()["items"])


async def test_preferences_choose_which_kinds_also_come_by_email(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    defaults = await api.get("/api/v1/notifications/preferences", headers=as_(Persona.ARJUN))
    chosen = await api.put(
        "/api/v1/notifications/preferences",
        # A repeat, and a topic no one is notified of (the payroll job's own request).
        json={
            "email_kinds": ["approval.reminder", "approval.reminder", "payroll.compute_requested"]
        },
        headers=as_(Persona.ARJUN),
    )
    unknown = await api.put(
        "/api/v1/notifications/preferences",
        json={"email_kinds": ["leave.gossip"]},
        headers=as_(Persona.ARJUN),
    )
    (event_id,) = await notify_arjun(api, as_, company, jobs)
    reread = await api.get("/api/v1/notifications/preferences", headers=as_(Persona.ARJUN))

    everything = [topic.value for topic in NOTIFIED_TOPICS]
    assert Topic.PAYROLL_COMPUTE_REQUESTED not in everything
    assert defaults.status_code == 200, defaults.text
    assert sorted(defaults.json()["email_kinds"]) == sorted(everything)
    assert sorted(defaults.json()["available_kinds"]) == sorted(everything)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["email_kinds"] == ["approval.reminder"]
    assert (unknown.status_code, unknown.json()["type"]) == (422, PROBLEM + "validation-failed")
    # In the app, but not by email: Arjun wants only reminders by email.
    assert delivered(company, event_id) == (1, 0)
    assert reread.json()["email_kinds"] == ["approval.reminder"]


# The live stream


def stream_events(body: str, event_name: str = "notification") -> list[dict[str, Any]]:
    """Return the events of one name in a server-sent event stream, with their data."""
    events = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.split("\n"):
            name, _, value = line.partition(":")
            if name in {"event", "data", "id"}:
                fields[name] = value.strip()
        if fields.get("event") == event_name:
            events.append({"id": fields.get("id"), "data": json.loads(fields["data"])})
    return events


async def test_an_open_stream_receives_a_new_notification_and_only_its_own(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    company_app.state.stream_lifetime = timedelta(seconds=STREAM_SECONDS)
    broker = company_app.state.broker
    arjun, priya = people[Persona.ARJUN].user_id, people[Persona.PRIYA].user_id
    arjuns_stream = asyncio.create_task(api.get("/api/v1/stream", headers=as_(Persona.ARJUN)))
    priyas_stream = asyncio.create_task(api.get("/api/v1/stream", headers=as_(Persona.PRIYA)))
    # The worker publishes through Postgres, as a separate process would.
    publisher = PostgresBroker(company.app_url)
    worker_side = dataclasses.replace(jobs.deps, broker=publisher)
    try:
        await until(
            lambda: broker.subscriber_count(arjun) == 1 and broker.subscriber_count(priya) == 1
        )
        event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
        await consumers.notify(worker_side, uuid.UUID(event_id))
        arjuns, priyas = await asyncio.gather(arjuns_stream, priyas_stream)
    finally:
        await publisher.aclose()

    assert arjuns.status_code == 200, arjuns.text
    assert arjuns.headers["content-type"].startswith("text/event-stream")
    assert arjuns.headers["cache-control"] == "no-store"
    ((notification_id,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.notifications WHERE event_id = %s", (event_id,)
    )
    (received,) = stream_events(arjuns.text)
    assert received["id"] == str(notification_id)
    assert received["data"]["kind"] == "leave.requested"
    assert received["data"]["unread"] == 1
    assert received["data"]["title"] == "Priya Nair asked for 1 day off"
    assert stream_events(priyas.text) == []
    assert "retry:" in arjuns.text


async def test_a_stream_passes_over_other_events_and_other_peoples_notifications(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    company_app.state.stream_lifetime = timedelta(seconds=STREAM_SECONDS)
    broker = company_app.state.broker
    arjun = people[Persona.ARJUN].user_id
    ((priyas,),) = fetch_all(
        company.owner_url,
        "INSERT INTO app.notifications (user_id, kind, title, body, created_at) "
        "VALUES (%s, 'leave.decided', 'Leave approved', 'Enjoy the break.', %s) RETURNING id",
        (people[Persona.PRIYA].user_id, datetime(2026, 10, 26, 4, 30, tzinfo=UTC)),
    )
    (event_id,) = await notify_arjun(api, as_, company, jobs)
    ((arjuns,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.notifications WHERE event_id = %s", (event_id,)
    )
    stream = asyncio.create_task(api.get("/api/v1/stream", headers=as_(Persona.ARJUN)))
    await until(lambda: broker.subscriber_count(arjun) == 1)

    # In order: another kind of event, one of Arjun's assistant runs (it has a stream of its
    # own), someone else's notification, then Arjun's own. Arjun's arriving shows the ones before
    # it were read and passed over, not lost on the way.
    for event in (
        BrokerEvent("presence", uuid.uuid4()),
        BrokerEvent(AGENT_RUN_EVENT, uuid.uuid4()),
        BrokerEvent("notification", priyas),
        BrokerEvent("notification", arjuns),
    ):
        await broker.publish(arjun, event)
    response = await stream

    assert response.status_code == 200, response.text
    assert [item["id"] for item in stream_events(response.text)] == [str(arjuns)]
    assert stream_events(response.text, AGENT_RUN_EVENT) == []


@pytest.mark.parametrize(
    ("event_name", "field"),
    [(PAYROLL_PROGRESS_EVENT, "run_id"), (KNOWLEDGE_PROGRESS_EVENT, "version_id")],
    ids=["payroll-run", "document-version"],
)
async def test_progress_reaches_only_the_people_it_is_sent_to(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    people: dict[Persona, Principal],
    event_name: str,
    field: str,
) -> None:
    company_app.state.stream_lifetime = timedelta(seconds=STREAM_SECONDS)
    broker = company_app.state.broker
    rohan, arjun = people[Persona.ROHAN].user_id, people[Persona.ARJUN].user_id
    record_id = uuid.uuid4()
    rohans_stream = asyncio.create_task(api.get("/api/v1/stream", headers=as_(Persona.ROHAN)))
    arjuns_stream = asyncio.create_task(api.get("/api/v1/stream", headers=as_(Persona.ARJUN)))
    await until(lambda: broker.subscriber_count(rohan) == 1 and broker.subscriber_count(arjun) == 1)

    await broker.publish(rohan, BrokerEvent(event_name, record_id))
    rohans, arjuns = await asyncio.gather(rohans_stream, arjuns_stream)

    assert rohans.status_code == 200, rohans.text
    # The record's id and nothing else, with no event id: progress is not resumed on reconnect.
    assert stream_events(rohans.text, event_name) == [{"id": None, "data": {field: str(record_id)}}]
    assert stream_events(rohans.text) == []
    assert stream_events(arjuns.text, event_name) == []


async def test_a_stream_ends_cleanly_when_the_broker_is_unreachable(
    api: httpx.AsyncClient,
    company_app: FastAPI,
    as_: SignIn,
    logs: LogCapture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Redis has gone away: nothing listens on port 1, so subscribing fails at once.
    unreachable = RedisBroker("redis://127.0.0.1:1/0")
    monkeypatch.setattr(company_app.state.broker, "subscribe", unreachable.subscribe)
    try:
        # The default lifetime is ten minutes: a stream that did not end would time out here.
        response = await asyncio.wait_for(
            api.get("/api/v1/stream", headers=as_(Persona.ARJUN)), STREAM_SECONDS
        )
    finally:
        await unreachable.aclose()

    assert response.status_code == 200, response.text
    lines = [line for line in response.text.splitlines() if line]
    assert lines == [": connected", "retry: 3000"]
    (warning,) = logs.events("stream_broker_unavailable")
    assert warning["level"] == "warning"
    assert warning["error"] == "Redis is unreachable: ConnectionError."


async def test_a_stream_needs_a_signed_in_user(api: httpx.AsyncClient) -> None:
    response = await api.get("/api/v1/stream")

    assert response.status_code == 401


# Admin views


async def test_admins_read_the_mock_email_outbox(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    await notify_arjun(api, as_, company, jobs, days=2)

    first_page = await api.get(
        "/api/v1/admin/emails", params={"limit": "1"}, headers=as_(Persona.KABIR)
    )
    second_page = await api.get(
        "/api/v1/admin/emails",
        params={"limit": "1", "cursor": first_page.json()["next_cursor"]},
        headers=as_(Persona.KABIR),
    )
    for_hr = await api.get("/api/v1/admin/emails", headers=as_(Persona.MEERA))

    assert first_page.status_code == 200, first_page.text
    emails = first_page.json()["items"] + second_page.json()["items"]
    assert [email["to_address"] for email in emails] == ["arjun.mehta@example.com"] * 2
    assert emails[0]["subject"] == "Priya Nair asked for 1 day off"
    assert emails[0]["body_text"].endswith(
        "You receive this email because of your Verve notification settings."
    )
    assert "Open: /app/approvals" in emails[0]["body_text"]
    assert emails[0]["id"] > emails[1]["id"]
    assert for_hr.status_code == 403


async def test_people_without_a_user_are_emailed_whatever_the_users_chose(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A rule that emails someone without a user, as candidate emails do; Arjun wants no email.
    letter = ExternalEmail("asha.verma@mail.example.com", "Your request", "Thank you.\n\nFooter.")

    async def thank(_session: Any, _event: DomainEvent) -> list[ExternalEmail]:
        return [letter]

    monkeypatch.setattr(messages, "EXTERNAL_EMAILS", {Topic.LEAVE_REQUESTED: thank})
    chosen = await api.put(
        "/api/v1/notifications/preferences", json={"email_kinds": []}, headers=as_(Persona.ARJUN)
    )
    assert chosen.status_code == 200, chosen.text

    (event_id,) = await notify_arjun(api, as_, company, jobs)
    again = await consumers.email(jobs.deps, uuid.UUID(event_id))

    # Stored as the rule wrote it, under the event's topic, once.
    assert fetch_all(
        company.owner_url,
        "SELECT to_address, subject, body_text, kind FROM app.email_outbox WHERE event_id = %s",
        (event_id,),
    ) == [(letter.to, letter.subject, letter.body, "leave.requested")]
    assert again == 0


def failed_job(company: Database, event_id: str) -> int:
    """Queue a consumer job of the event and have it fail for good, as five failed runs would."""
    ((job_id,),) = fetch_all(
        company.owner_url,
        "INSERT INTO procrastinate.procrastinate_jobs (queue_name, task_name, args, status, "
        "queueing_lock) VALUES ('events', 'verve.notify', "
        "jsonb_build_object('event_id', %s::text), 'doing', 'notify:' || %s::text) RETURNING id",
        (event_id, event_id),
    )
    # As the app's role, whose search path finds the queue's tables, as the worker would.
    fetch_all(
        company.app_url,
        "SELECT procrastinate.procrastinate_finish_job_v1(%s, 'failed', false)",
        (job_id,),
    )
    found: int = job_id
    return found


async def test_admins_see_the_jobs_and_retry_a_failed_one(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
    job_id = failed_job(company, event_id)

    failed = await api.get(
        "/api/v1/admin/jobs", params={"status": "failed"}, headers=as_(Persona.KABIR)
    )
    retried = await api.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=as_(Persona.KABIR))
    again = await api.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=as_(Persona.KABIR))
    missing = await api.post("/api/v1/admin/jobs/999999/retry", headers=as_(Persona.KABIR))
    for_hr = await api.get("/api/v1/admin/jobs", headers=as_(Persona.MEERA))
    await jobs.work()

    assert failed.status_code == 200, failed.text
    (shown,) = failed.json()["items"]
    assert (shown["id"], shown["task"], shown["queue"], shown["args"]) == (
        job_id,
        "verve.notify",
        "events",
        {"event_id": event_id},
    )
    assert shown["last_event_at"] is not None
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "todo"
    assert (again.status_code, again.json()["type"]) == (409, PROBLEM + "conflict")
    assert missing.status_code == 404
    assert for_hr.status_code == 403
    assert fetch_all(
        company.owner_url,
        "SELECT actor_user_id, after ->> 'job_id' FROM audit.audit_log "
        "WHERE action = 'job.retried'",
    ) == [(people[Persona.KABIR].user_id, str(job_id))]
    # Run again, the job delivered the notification it had failed to deliver.
    assert delivered(company, event_id)[0] == 1


async def test_a_failed_job_whose_copy_waits_in_the_queue_is_not_retried(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
    job_id = failed_job(company, event_id)
    # The relay deferred the event again meanwhile: that copy holds the queueing lock.
    await jobs.relay().drain()

    response = await api.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=as_(Persona.KABIR))

    assert (response.status_code, response.json()["type"]) == (409, PROBLEM + "conflict")
    assert "already waits" in response.json()["detail"]
