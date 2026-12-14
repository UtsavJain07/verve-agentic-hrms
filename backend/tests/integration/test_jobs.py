"""Background work on the seeded company: the outbox relay, the consumers and the periodic jobs.

Everything runs as `verve_app`, the role the worker uses, through procrastinate's own schema.
Events come from real requests made through the API. The worker runs until the queue is empty,
and periodic jobs are called with the time they were scheduled for, as the worker would.
"""

import asyncio
import contextlib
import dataclasses
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from urllib.parse import urlsplit

import httpx
import pytest
from procrastinate import utils as procrastinate_utils

from testkit import LogCapture
from testkit.databases import Database, fetch_all
from testkit.jobs import ANCHOR, Jobs, ask_for_leave, delivered, until
from testkit.knowledge import upload_policy
from testkit.leave import application, apply, decide
from testkit.onboarding import every_onboarding_event
from testkit.payroll import new_run, read_run, take_step
from testkit.people import leave_type_id
from testkit.recruiting import every_recruiting_event
from testkit.timing import budget
from verve.core.broker import Broker, BrokerEvent, MemoryBroker, RedisBroker
from verve.core.config import AppProfile, WorkerSettings
from verve.core.db import url_with_credentials
from verve.core.security import Principal
from verve.jobs import consumers, schedules
from verve.jobs.app import make_job_app, retry_stalled
from verve.jobs.relay import Relay
from verve.jobs.worker import WorkerStartupError, run_worker
from verve.modules.events.models import Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.modules.identity.schemas import Persona
from verve.modules.notifications.messages import RECIPIENTS

type SignIn = Callable[[Persona], dict[str, str]]

NOW: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
# Daily jobs run just after midnight in Kolkata (UTC+5:30), on the day after the day they close.
FIRST_OF_NOVEMBER: Final = datetime(2026, 10, 31, 18, 35, tzinfo=UTC)
FIRST_OF_DECEMBER: Final = datetime(2026, 11, 30, 18, 35, tzinfo=UTC)
NEW_YEAR: Final = datetime(2026, 12, 31, 18, 40, tzinfo=UTC)
# The exits job's runs at 00:20 in Kolkata on 25 and 26 December. EMP-1141's last working day is
# 25 December, so the run on that day leaves EMP-1141 on notice and the next one completes the exit.
CHRISTMAS_EXITS: Final = datetime(2026, 12, 24, 18, 50, tzinfo=UTC)
BOXING_DAY_EXITS: Final = datetime(2026, 12, 25, 18, 50, tzinfo=UTC)
# Topics whose events the every-kind test below does not make yet: a version that adds topics
# lists them here until it does.
AWAITING_FLOWS: Final[frozenset[Topic]] = frozenset()
NEXT_MONDAY: Final = date(2026, 11, 2)
THOUSAND: Final = 1000
ACCRUAL_SECONDS: Final = 10.0
JOBS_OF_EVENT: Final = (
    "SELECT task_name, status::text FROM procrastinate.procrastinate_jobs "
    "WHERE args ->> 'event_id' = %s ORDER BY task_name, id"
)


def publications(company: Database, event_id: str) -> tuple[Any, ...]:
    ((published_at, attempts),) = fetch_all(
        company.owner_url,
        "SELECT published_at, attempts FROM app.domain_events WHERE id = %s",
        (event_id,),
    )
    return published_at, attempts


class SimulatedCrashError(Exception):
    """Stands for the relay's process dying at the worst moment."""


async def crash(_: Sequence[uuid.UUID]) -> None:
    raise SimulatedCrashError


# Relay and consumers


async def test_an_event_reaches_the_inbox_and_the_mailbox_once(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)

    relayed = await jobs.relay().drain()
    await jobs.work()
    relayed_again = await jobs.relay().drain()
    await jobs.work()

    assert (relayed, relayed_again) == (1, 0)
    assert delivered(company, event_id) == (1, 1)
    assert fetch_all(
        company.owner_url,
        "SELECT n.user_id, n.kind, n.title, e.to_address FROM app.notifications n "
        "JOIN app.email_outbox e ON e.event_id = n.event_id WHERE n.event_id = %s",
        (event_id,),
    ) == [
        (
            people[Persona.ARJUN].user_id,
            "leave.requested",
            "Priya Nair asked for 1 day off",
            "arjun.mehta@example.com",
        )
    ]
    assert fetch_all(company.owner_url, JOBS_OF_EVENT, (event_id,)) == [
        ("verve.email", "succeeded"),
        ("verve.notify", "succeeded"),
    ]
    assert publications(company, event_id)[1] == 1
    ((notification_id,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.notifications WHERE event_id = %s", (event_id,)
    )
    assert jobs.broker.published == [
        (people[Persona.ARJUN].user_id, BrokerEvent("notification", notification_id))
    ]


async def test_a_relay_stopped_before_marking_delivers_once_after_its_restart(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)

    with pytest.raises(SimulatedCrashError):
        await jobs.relay(after_deferred=crash).relay_once()
    unpublished = publications(company, event_id)
    # The jobs deferred before the stop run; then the restarted relay defers the event again.
    await jobs.work()
    after_restart = await jobs.relay().drain()
    await jobs.work()

    assert unpublished == (None, 0)
    assert after_restart == 1
    assert delivered(company, event_id) == (1, 1)
    assert publications(company, event_id)[1] == 1
    assert fetch_all(company.owner_url, JOBS_OF_EVENT, (event_id,)) == [
        ("verve.email", "succeeded"),
        ("verve.email", "succeeded"),
        ("verve.notify", "succeeded"),
        ("verve.notify", "succeeded"),
    ]
    # Only the first run of the consumer created the notification, so only it was announced.
    assert len(jobs.broker.published) == 1


async def test_a_relay_restarted_before_the_jobs_ran_does_not_queue_them_twice(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)

    with pytest.raises(SimulatedCrashError):
        await jobs.relay(after_deferred=crash).relay_once()
    after_restart = await jobs.relay().drain()
    waiting = fetch_all(company.owner_url, JOBS_OF_EVENT, (event_id,))
    await jobs.work()

    assert after_restart == 1
    assert waiting == [("verve.email", "todo"), ("verve.notify", "todo")]
    assert delivered(company, event_id) == (1, 1)


async def test_an_event_whose_jobs_cannot_be_queued_waits_for_the_next_pass(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
    # A queue that was never opened refuses every job, as an unreachable one would.
    unreachable = make_job_app(company.app_url, max_size=1, scheduled=False)

    refused = await Relay(jobs.deps.sessions, unreachable).relay_once()
    after_failure = fetch_all(
        company.owner_url,
        "SELECT published_at, attempts, last_error IS NOT NULL FROM app.domain_events "
        "WHERE id = %s",
        (event_id,),
    )
    relayed = await jobs.relay().relay_once()

    assert refused == 0
    assert after_failure == [(None, 1, True)]
    assert relayed == 1
    assert publications(company, event_id)[1] == 2


async def test_two_relays_at_once_hand_each_event_over_once(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_ids = [
        await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY + timedelta(days=day))
        for day in range(3)
    ]

    counts = await asyncio.gather(jobs.relay().relay_once(), jobs.relay().relay_once())

    assert sum(counts) == len(event_ids)
    for event_id in event_ids:
        assert fetch_all(company.owner_url, JOBS_OF_EVENT, (event_id,)) == [
            ("verve.email", "todo"),
            ("verve.notify", "todo"),
        ]


async def test_a_consumer_run_twice_adds_nothing_the_second_time(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    event_id = uuid.UUID(await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY))

    first = (
        await consumers.notify(jobs.deps, event_id),
        await consumers.email(jobs.deps, event_id),
    )
    second = (
        await consumers.notify(jobs.deps, event_id),
        await consumers.email(jobs.deps, event_id),
    )
    gone = (
        await consumers.notify(jobs.deps, uuid.UUID(int=1)),
        await consumers.email(jobs.deps, uuid.UUID(int=1)),
    )

    assert (first, second, gone) == ((1, 1), (0, 0), (0, 0))
    assert len(jobs.broker.published) == 1


class HangingBroker(MemoryBroker):
    """A broker whose publish never returns, like a server that stopped answering."""

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:  # noqa: ARG002
        await asyncio.Event().wait()


@pytest.mark.parametrize(
    "broken",
    [
        # Nothing listens on port 1, so every publish is refused at once.
        pytest.param(lambda: RedisBroker("redis://127.0.0.1:1/0"), id="refused"),
        pytest.param(HangingBroker, id="hanging"),
    ],
)
async def test_a_broker_that_fails_does_not_fail_the_notifications(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    logs: LogCapture,
    people: dict[Persona, Principal],
    broken: Callable[[], Broker],
) -> None:
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
    broker = broken()
    started = time.monotonic()
    try:
        # A guard of its own, so a publish that is never cut off fails here instead of hanging.
        created = await asyncio.wait_for(
            consumers.notify(dataclasses.replace(jobs.deps, broker=broker), uuid.UUID(event_id)),
            timeout=consumers.PUBLISH_TIMEOUT_SECONDS * 5,
        )
    finally:
        await broker.aclose()
    elapsed = time.monotonic() - started

    assert created == 1
    assert elapsed < consumers.PUBLISH_TIMEOUT_SECONDS + 1
    assert fetch_all(
        company.owner_url, "SELECT user_id FROM app.notifications WHERE event_id = %s", (event_id,)
    ) == [(people[Persona.ARJUN].user_id,)]
    (warning,) = logs.events("broker_publish_failed")
    assert (warning["level"], warning["event_id"], warning["unsent"]) == ("warning", event_id, 1)


async def test_a_request_hr_decides_reaches_every_hr_user_but_the_one_who_asked(
    company: Database, jobs: Jobs
) -> None:
    # Isaac's pending request waits for HR as a group; its event went out with the seed's data,
    # so the consumer is called on a copy recorded now.
    ((event_id,),) = fetch_all(
        company.owner_url,
        "INSERT INTO app.domain_events (topic, aggregate_type, aggregate_id, payload, "
        "occurred_at) SELECT 'leave.requested', 'leave_request', r.id, jsonb_build_object("
        "'request_id', r.id, 'code', r.code, 'employee_id', r.employee_id, "
        "'employee_name', 'Isaac', 'leave_type', 'Casual leave', 'start_date', r.start_date, "
        "'end_date', r.end_date, 'days', r.days, 'approver_id', NULL, 'approver_rule', 'hr'), "
        "'2026-10-26 04:30+00' "
        "FROM app.leave_requests r WHERE r.code = 'LV-0148' RETURNING id",
    )
    ((hr_users,),) = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.users WHERE role = 'hr' AND is_active"
    )

    created = await consumers.notify(jobs.deps, event_id)

    assert created == hr_users
    assert fetch_all(
        company.owner_url,
        "SELECT DISTINCT u.role FROM app.notifications n JOIN app.users u ON u.id = n.user_id "
        "WHERE n.event_id = %s",
        (event_id,),
    ) == [("hr",)]


async def review_and_announce(
    api: httpx.AsyncClient, as_: SignIn, people: dict[Persona, Principal]
) -> None:
    """Arjun writes their own review and Priya's, and Meera publishes an important post."""
    arjun, meera = as_(Persona.ARJUN), as_(Persona.MEERA)
    cycles = (await api.get("/api/v1/performance/cycles", headers=arjun)).json()
    (active,) = [cycle for cycle in cycles if cycle["status"] == "active"]
    reviews = f"/api/v1/performance/cycles/{active['id']}/reviews"
    (own,) = (await api.get(reviews, params={"scope": "mine"}, headers=arjun)).json()["items"]
    to_write = (await api.get(reviews, params={"scope": "to_write"}, headers=arjun)).json()
    (priyas,) = [
        review
        for review in to_write["items"]
        if review["employee"]["id"] == str(people[Persona.PRIYA].employee_id)
    ]
    own_review = await api.post(
        f"/api/v1/performance/reviews/{own['id']}/self",
        json={"rating": 4, "text": "Shipped the release and mentored a new colleague."},
        headers=arjun,
    )
    assert own_review.status_code == 200, own_review.text
    manager_review = await api.post(
        f"/api/v1/performance/reviews/{priyas['id']}/manager",
        json={"rating": 3, "text": "A solid half; the next step is owning a larger area."},
        headers=arjun,
    )
    assert manager_review.status_code == 200, manager_review.text
    post = await api.post(
        "/api/v1/announcements",
        json={
            "title": "Office closed on Friday",
            "body_md": "The office is closed for maintenance.",
            "priority": "important",
        },
        headers=meera,
    )
    assert post.status_code == 201, post.text
    published = await api.post(
        f"/api/v1/announcements/{post.json()['id']}/publish", json={}, headers=meera
    )
    assert published.status_code == 200, published.text


async def run_payroll(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    """Meera computes and submits October's payroll and Rohan finalizes it; Priya asks to change
    their bank account, and Meera approves the change that has waited since the seed."""
    meera, rohan, priya = as_(Persona.MEERA), as_(Persona.ROHAN), as_(Persona.PRIYA)
    run = await new_run(api, meera)
    asked = await take_step(api, meera, run, "compute")
    assert asked.status_code == 202, asked.text
    # The worker computes the run: the relay hands the request to the compute job.
    await jobs.relay().drain()
    await jobs.work()
    run = await read_run(api, meera, run["id"])
    assert run["status"] == "computed", run
    # The seeded bank change left one person without an account: a high anomaly blocks review.
    blocking = await api.get(
        f"/api/v1/payroll/runs/{run['id']}/anomalies",
        params={"status": "open", "severity": "high"},
        headers=meera,
    )
    for anomaly in blocking.json():
        accepted = await api.post(
            f"/api/v1/payroll/anomalies/{anomaly['id']}/accept",
            json={"note": "Their new account waits for HR's approval."},
            headers=meera | {"If-Match": f'"{anomaly["version"]}"'},
        )
        assert accepted.status_code == 200, accepted.text
    run = await read_run(api, meera, run["id"])
    submitted = await take_step(api, meera, run, "submit-review", {"note": "October, checked."})
    assert submitted.status_code == 200, submitted.text
    run = await read_run(api, rohan, run["id"])
    finalized = await take_step(api, rohan, run, "finalize")
    assert finalized.status_code == 200, finalized.text
    changed = await api.post(
        "/api/v1/me/bank-account-changes",
        json={"account_number": "000123456789", "reason": "Moved to a new bank."},
        headers=priya,
    )
    assert changed.status_code == 201, changed.text
    ((waiting,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.approvals WHERE subject_type = 'bank_change' "
        "AND status = 'pending' AND requested_by <> %s",
        (people[Persona.PRIYA].employee_id,),
    )
    decided = await decide(api, meera, str(waiting), "approve")
    assert decided.status_code == 200, decided.text


async def test_every_kind_of_event_reaches_the_people_it_concerns(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    casual = leave_type_id(company.owner_url, "CL")
    earned = leave_type_id(company.owner_url, "EL")
    priya, arjun = as_(Persona.PRIYA), as_(Persona.ARJUN)
    approved = await apply(api, priya, application(casual, NEXT_MONDAY, NEXT_MONDAY))
    dropped = await apply(
        api,
        priya,
        application(casual, NEXT_MONDAY + timedelta(days=1), NEXT_MONDAY + timedelta(days=1)),
    )
    # One cancelled while it waits (its approver hears), one after approval (the manager hears).
    await api.post(f"/api/v1/leave/requests/{dropped.json()['id']}/cancel", headers=priya)
    await decide(api, arjun, approved.json()["approval_id"], "approve", "Enjoy")
    await api.post(f"/api/v1/leave/requests/{approved.json()['id']}/cancel", headers=priya)
    # A week of earned leave that began this morning, cut short.
    week = await apply(api, priya, application(earned, ANCHOR, ANCHOR + timedelta(days=4)))
    await decide(api, arjun, week.json()["approval_id"], "approve")
    await api.post(f"/api/v1/leave/requests/{week.json()['id']}/withdraw", headers=priya)
    correction = await api.post(
        "/api/v1/attendance/regularisations",
        json={
            "work_date": "2026-10-19",
            "check_in": "09:30",
            "check_out": "18:30",
            "reason": "Forgot to clock out",
        },
        headers=priya,
    )
    await decide(api, arjun, correction.json()["approval_id"], "reject", "No badge record")
    await schedules.remind(jobs.deps, NOW)
    await schedules.exits(jobs.deps, BOXING_DAY_EXITS)
    await review_and_announce(api, as_, people)
    await run_payroll(api, as_, company, jobs, people)
    recruiting = await every_recruiting_event(api, as_, company.owner_url, people)
    await every_onboarding_event(api, as_, jobs.deps, recruiting["application"], NOW)
    # Meera uploads a policy; the worker reads it, and Meera hears that it is ready to publish.
    uploaded = await upload_policy(api, as_(Persona.MEERA) | {"Idempotency-Key": str(uuid.uuid4())})
    assert uploaded.status_code == 201, uploaded.text
    await jobs.relay().drain()
    await jobs.work()

    await jobs.relay().drain()
    await jobs.work()

    reached = fetch_all(
        company.owner_url,
        "SELECT e.topic, count(n.id) FROM app.domain_events e "
        "LEFT JOIN app.notifications n ON n.event_id = e.id GROUP BY e.id, e.topic",
    )
    # Every topic that notifies people (all but the compute request and the uploaded resume and
    # document, which only start a job) has messages, and reached someone: a topic that gains
    # them needs a flow above, or waits for one in `AWAITING_FLOWS`.
    notified = {topic.value for topic in NOTIFIED_TOPICS}
    flowed = notified - {topic.value for topic in AWAITING_FLOWS}
    assert {topic.value for topic in RECIPIENTS} == notified
    assert {topic for topic, _ in reached} - flowed == {
        "payroll.compute_requested",
        "document.uploaded",
    }
    assert {topic for topic, _ in reached if topic in notified} == flowed
    assert all(count >= 1 for topic, count in reached if topic in notified)
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM procrastinate.procrastinate_jobs WHERE status <> 'succeeded'",
    ) == [(0,)]


async def test_the_relay_wakes_up_on_a_new_event_without_waiting_for_its_sweep(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    stop = asyncio.Event()
    # The sweep would only come after a minute: a quick publication means the NOTIFY woke it.
    relay = jobs.relay(listen_url=company.app_url, sweep_seconds=60.0)
    running = asyncio.create_task(relay.run(stop))
    try:
        event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
        await until(lambda: publications(company, event_id)[0] is not None, seconds=5.0)
    finally:
        stop.set()
        await running

    assert fetch_all(company.owner_url, JOBS_OF_EVENT, (event_id,)) == [
        ("verve.email", "todo"),
        ("verve.notify", "todo"),
    ]


async def test_the_worker_process_relays_events_and_runs_their_jobs_until_stopped(
    api: httpx.AsyncClient, as_: SignIn, company: Database
) -> None:
    settings = WorkerSettings(
        _env_file=None,
        database_url=company.app_url,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        worker_concurrency=1,
    )
    workers = "SELECT count(*) FROM procrastinate.procrastinate_workers"
    worker = asyncio.create_task(run_worker(settings))
    try:
        await until(lambda: fetch_all(company.owner_url, workers) == [(1,)])
        ready = await api.get("/health/ready")
        event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
        await until(lambda: delivered(company, event_id) == (1, 1))
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert ready.json()["checks"]["jobs"]["status"] == "ok"
    assert ready.json()["checks"]["jobs"]["workers"] == 1


@pytest.mark.parametrize(
    ("field", "role", "setting", "flag"),
    [
        pytest.param(
            "database_url_direct",
            "owner_url",
            "DATABASE_URL_DIRECT",
            "owns_protected_tables",
            id="direct-url-of-the-owner",
        ),
        pytest.param("database_url", "admin_url", "DATABASE_URL", "superuser", id="superuser"),
    ],
)
async def test_the_worker_refuses_to_start_as_a_role_that_bypasses_row_level_security(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    logs: LogCapture,
    field: str,
    role: str,
    setting: str,
    flag: str,
) -> None:
    unsafe_url = getattr(company, role)
    parts = urlsplit(unsafe_url)
    if parts.password is None:
        # A server that trusts local connections, as in CI, needs no password and ignores one, so
        # give the URL a password anyway: the test still checks that it never reaches the logs.
        unsafe_url = url_with_credentials(unsafe_url, parts.username or "", "never-logged")
    settings = WorkerSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        worker_concurrency=1,
        **({"database_url": company.app_url} | {field: unsafe_url}),
    )
    event_id = await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)

    with pytest.raises(WorkerStartupError, match=f"^{setting} connects as the role"):
        await run_worker(settings)

    (refused,) = logs.events("worker_refused_unsafe_role")
    assert (refused["level"], refused["setting"], refused[flag]) == ("critical", setting, True)
    assert not logs.events("worker_started")
    password = urlsplit(unsafe_url).password
    assert password
    assert password not in logs.text
    # Nothing ran: no worker registered, and the event still waits in the outbox.
    assert fetch_all(
        company.owner_url, "SELECT count(*) FROM procrastinate.procrastinate_workers"
    ) == [(0,)]
    assert publications(company, event_id) == (None, 0)


# Periodic jobs


def accruals(company: Database, period: str) -> list[tuple[Any, ...]]:
    """Return how many accrual entries each leave type has for `period`, and the most per person."""
    return fetch_all(
        company.owner_url,
        "SELECT t.code, count(*), max(per_person) FROM (SELECT leave_type_id, "
        "count(*) OVER (PARTITION BY employee_id, leave_type_id) AS per_person "
        "FROM app.leave_ledger WHERE entry_type = 'accrual' AND period = %s) l "
        "JOIN app.leave_types t ON t.id = l.leave_type_id GROUP BY t.code ORDER BY t.code",
        (period,),
    )


async def test_accrual_writes_each_entry_once_however_often_it_runs(
    company: Database, jobs: Jobs
) -> None:
    this_month = await schedules.accrue(jobs.deps, NOW)
    first = await schedules.accrue(jobs.deps, FIRST_OF_NOVEMBER)
    again = await schedules.accrue(jobs.deps, FIRST_OF_NOVEMBER + timedelta(days=1))
    together = await asyncio.gather(
        schedules.accrue(jobs.deps, FIRST_OF_DECEMBER),
        schedules.accrue(jobs.deps, FIRST_OF_DECEMBER),
    )
    ((current,),) = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.employees WHERE status <> 'exited'"
    )

    # October was credited with the seeded history; the people who left earn nothing more.
    assert this_month == 0
    assert first == 2 * current
    assert again == 0
    assert sorted(together) == [0, 2 * current]
    assert accruals(company, "2026-11") == [("CL", current, 1), ("EL", current, 1)]
    assert accruals(company, "2026-12") == [("CL", current, 1), ("EL", current, 1)]
    assert fetch_all(
        company.owner_url,
        "SELECT DISTINCT t.code, l.days FROM app.leave_ledger l JOIN app.leave_types t "
        "ON t.id = l.leave_type_id WHERE entry_type = 'accrual' AND period = '2026-11' "
        "ORDER BY t.code",
    ) == [("CL", Decimal("1.00")), ("EL", Decimal("1.50"))]


async def test_accrual_for_a_thousand_people_takes_under_ten_seconds(
    company: Database, jobs: Jobs
) -> None:
    ((seeded,),) = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.employees WHERE status <> 'exited'"
    )
    fetch_all(
        company.owner_url,
        "INSERT INTO app.employees (id, code, first_name, last_name, preferred_name, work_email, "
        "title, grade, department_id, location_id, manager_id, employment_type, status, "
        "join_date, exit_date, exit_reason, skills, tile_color, created_at, updated_at, version) "
        "SELECT gen_random_uuid(), 'EMP-' || (5000 + g), 'Load', 'Person ' || g, NULL, "
        "'load.person.' || g || '@example.com', e.title, e.grade, e.department_id, "
        "e.location_id, e.manager_id, e.employment_type, 'active', e.join_date, NULL, NULL, "
        "e.skills, e.tile_color, e.created_at, e.updated_at, 1 "
        "FROM app.employees e, generate_series(1, %s) g WHERE e.code = 'EMP-1028' RETURNING id",
        (THOUSAND - seeded,),
    )
    ((current,),) = fetch_all(
        company.owner_url, "SELECT count(*) FROM app.employees WHERE status <> 'exited'"
    )

    started = time.perf_counter()
    written = await schedules.accrue(jobs.deps, FIRST_OF_NOVEMBER)
    elapsed = time.perf_counter() - started

    assert current == THOUSAND
    # Everyone earns the month's casual and earned leave; the newcomers also get the year's
    # sick leave, credited up front the first time accrual runs for them.
    assert written == 2 * THOUSAND + (THOUSAND - seeded)
    assert elapsed < budget(ACCRUAL_SECONDS)


async def test_the_year_end_expires_what_is_above_the_carry_forward_cap_once(
    company: Database, jobs: Jobs, people: dict[Persona, Principal]
) -> None:
    first = await schedules.close_leave_year(jobs.deps, NEW_YEAR)
    again = await schedules.close_leave_year(jobs.deps, NEW_YEAR + timedelta(hours=1))

    assert first > 0
    assert again == 0
    # Priya had 10 casual, 30.5 earned and 12 sick days: earned leave keeps 30, the rest go.
    assert fetch_all(
        company.owner_url,
        "SELECT t.code, l.days, l.period FROM app.leave_ledger l JOIN app.leave_types t "
        "ON t.id = l.leave_type_id WHERE l.entry_type = 'expire' AND l.employee_id = %s "
        "ORDER BY t.code",
        (people[Persona.PRIYA].employee_id,),
    ) == [
        ("CL", Decimal("-10.00"), "2026"),
        ("EL", Decimal("-0.50"), "2026"),
        ("SL", Decimal("-12.00"), "2026"),
    ]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM (SELECT employee_id, leave_type_id FROM app.leave_ledger "
        "WHERE entry_type = 'expire' GROUP BY 1, 2 HAVING count(*) > 1) d",
    ) == [(0,)]


async def test_open_punches_are_closed_once_after_midnight(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    for persona in (Persona.PRIYA, Persona.ARJUN):
        response = await api.post(
            "/api/v1/attendance/clock", json={"action": "in"}, headers=as_(persona)
        )
        assert response.status_code == 200, response.text
    tonight = datetime(2026, 10, 26, 18, 45, tzinfo=UTC)

    before_midnight = await schedules.close_attendance(jobs.deps, NOW)
    together = await asyncio.gather(
        schedules.close_attendance(jobs.deps, tonight),
        schedules.close_attendance(jobs.deps, tonight),
    )
    again = await schedules.close_attendance(jobs.deps, tonight + timedelta(days=1))

    assert before_midnight == 0
    assert sorted(together) == [0, 2]
    assert again == 0
    assert (
        fetch_all(
            company.owner_url,
            "SELECT status, note, version FROM app.attendance WHERE work_date = '2026-10-26' "
            "AND employee_id IN (%s, %s)",
            (people[Persona.PRIYA].employee_id, people[Persona.ARJUN].employee_id),
        )
        == [("needs_regularisation", "Closed at midnight: no clock-out", 2)] * 2
    )
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'attendance.auto_closed'",
    ) == [(2,)]


async def test_reminders_go_out_at_most_once_a_day(company: Database, jobs: Jobs) -> None:
    versions = fetch_all(company.owner_url, "SELECT id, version FROM app.approvals ORDER BY id")

    today = await schedules.remind(jobs.deps, NOW)
    an_hour_later = await schedules.remind(jobs.deps, NOW + timedelta(hours=1))
    tomorrow = await asyncio.gather(
        schedules.remind(jobs.deps, NOW + timedelta(days=1)),
        schedules.remind(jobs.deps, NOW + timedelta(days=1)),
    )

    # Due within a day, or overdue: Harrison's, Isaac's and Shaurya's and the job opening waiting
    # for approval today; tomorrow all seven, the seeded bank-account change (due two days after it
    # was asked for) included.
    assert today == 4
    assert an_hour_later == 0
    assert sorted(tomorrow) == [0, 7]
    # One reminder a day each: the four due today got two, the others one.
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.domain_events WHERE topic = 'approval.reminder' "
        "GROUP BY aggregate_id ORDER BY 1",
    ) == [(1,), (1,), (1,), (2,), (2,), (2,), (2,)]
    assert fetch_all(
        company.owner_url,
        "SELECT DISTINCT reminded_on FROM app.approvals WHERE status = 'pending'",
    ) == [(date(2026, 10, 27),)]
    # Reminding is bookkeeping: an approver holding an approval can still decide it.
    assert fetch_all(company.owner_url, "SELECT id, version FROM app.approvals ORDER BY id") == (
        versions
    )


async def test_an_exit_takes_effect_the_night_after_the_last_working_day(
    company: Database, jobs: Jobs
) -> None:
    ((leaver, user_id),) = fetch_all(
        company.owner_url,
        "SELECT e.id, u.id FROM app.employees e LEFT JOIN app.users u ON u.employee_id = e.id "
        "WHERE e.code = 'EMP-1141'",
    )

    on_the_last_day = await schedules.exits(jobs.deps, CHRISTMAS_EXITS)
    together = await asyncio.gather(
        schedules.exits(jobs.deps, BOXING_DAY_EXITS), schedules.exits(jobs.deps, BOXING_DAY_EXITS)
    )

    assert on_the_last_day == 0
    assert sorted(together) == [0, 1]
    assert fetch_all(
        company.owner_url, "SELECT status, version FROM app.employees WHERE id = %s", (leaver,)
    ) == [("exited", 2)]
    if user_id is not None:
        assert fetch_all(
            company.owner_url, "SELECT is_active FROM app.users WHERE id = %s", (user_id,)
        ) == [(False,)]
    assert fetch_all(
        company.owner_url,
        "SELECT topic FROM app.domain_events WHERE aggregate_id = %s",
        (leaver,),
    ) == [("employee.exited",)]


async def test_an_exit_dated_today_is_completed_by_the_job_that_night(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA]
    recorded = await api.post(
        f"/api/v1/people/{priya.employee_id}/exit",
        json={"exit_date": ANCHOR.isoformat(), "reason": "Resigned"},
        headers=as_(Persona.MEERA),
    )
    status = (
        "SELECT e.status, u.is_active FROM app.employees e JOIN app.users u "
        "ON u.employee_id = e.id WHERE e.id = %s"
    )

    # The runs at 00:20 in Kolkata on Priya's last working day, then on the day after it.
    that_morning = await schedules.exits(jobs.deps, datetime(2026, 10, 25, 18, 50, tzinfo=UTC))
    working = fetch_all(company.owner_url, status, (priya.employee_id,))
    that_night = await schedules.exits(jobs.deps, datetime(2026, 10, 26, 18, 50, tzinfo=UTC))

    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["status"] == "notice"
    assert (that_morning, working) == (0, [("notice", True)])
    assert that_night == 1
    assert fetch_all(company.owner_url, status, (priya.employee_id,)) == [("exited", False)]


async def test_the_last_admins_exit_waits_while_the_others_go_ahead(
    company: Database, jobs: Jobs, people: dict[Persona, Principal]
) -> None:
    fetch_all(
        company.owner_url,
        "UPDATE app.employees SET status = 'notice', exit_date = '2026-12-20' "
        "WHERE id = %s RETURNING id",
        (people[Persona.KABIR].employee_id,),
    )

    completed = await schedules.exits(jobs.deps, BOXING_DAY_EXITS)

    assert completed == 1
    assert fetch_all(
        company.owner_url,
        "SELECT e.status, u.is_active FROM app.employees e JOIN app.users u "
        "ON u.employee_id = e.id WHERE e.id = %s",
        (people[Persona.KABIR].employee_id,),
    ) == [("notice", True)]


async def test_pruning_drops_old_keys_events_finished_jobs_and_model_calls(
    company: Database, jobs: Jobs, people: dict[Persona, Principal]
) -> None:
    owner = company.owner_url
    for key, created in (("old", "2026-10-24 04:00+00"), ("fresh", "2026-10-26 04:00+00")):
        fetch_all(
            owner,
            "INSERT INTO app.idempotency_keys (user_id, key, method, path, request_hash, "
            "response_status, response_body, created_at) VALUES (%s, %s, 'POST', '/x', "
            "decode('00', 'hex'), 201, '{}', %s) RETURNING key",
            (people[Persona.PRIYA].user_id, key, created),
        )
    for published in ("2026-10-10 04:00+00", "2026-10-25 04:00+00", None):
        fetch_all(
            owner,
            "INSERT INTO app.domain_events (topic, aggregate_type, aggregate_id, payload, "
            "occurred_at, published_at) VALUES ('leave.requested', 'leave_request', "
            "gen_random_uuid(), '{}', '2026-10-01 04:00+00', %s) RETURNING id",
            (published,),
        )
    for finished in ("2026-10-10 04:00+00", "2026-10-25 04:00+00"):
        ((job_id,),) = fetch_all(
            owner,
            "INSERT INTO procrastinate.procrastinate_jobs (queue_name, task_name, status) "
            "VALUES ('events', 'verve.notify', 'succeeded') RETURNING id",
        )
        fetch_all(
            owner,
            "INSERT INTO procrastinate.procrastinate_events (job_id, type, at) "
            "VALUES (%s, 'succeeded', %s) RETURNING id",
            (job_id, finished),
        )

    # Model calls are kept 90 days: one logged just before the cutoff, one just after it.
    for logged in ("2026-07-27 04:00+00", "2026-07-29 04:00+00"):
        fetch_all(
            owner,
            "INSERT INTO ai.llm_calls (created_at, quota_day, operation, purpose, mode, cassette, "
            "budget_class, tokens_in, tokens_out, latency_ms, retries, status) VALUES "
            "(%s, %s::date, 'chat', 'answer', 'fake', 'none', 'eval', 1, 1, 1, 0, 'ok') "
            "RETURNING id",
            (logged, logged[:10]),
        )

    pruned = await schedules.prune(jobs.deps, NOW)

    assert (
        pruned.idempotency_keys,
        pruned.events,
        pruned.jobs,
        pruned.files,
        pruned.llm_calls,
    ) == (1, 1, 1, 0, 1)
    assert fetch_all(owner, "SELECT created_at::date FROM ai.llm_calls") == [(date(2026, 7, 29),)]
    assert fetch_all(owner, "SELECT key FROM app.idempotency_keys") == [("fresh",)]
    assert fetch_all(owner, "SELECT published_at IS NULL FROM app.domain_events ORDER BY 1") == [
        (False,),
        (True,),
    ]
    assert fetch_all(owner, "SELECT count(*) FROM procrastinate.procrastinate_jobs") == [(1,)]


# The queue itself


async def test_a_job_whose_worker_stopped_is_queued_again(company: Database, jobs: Jobs) -> None:
    ((job_id,),) = fetch_all(
        company.owner_url,
        "INSERT INTO procrastinate.procrastinate_jobs (queue_name, task_name, args, status) "
        "VALUES ('events', 'verve.notify', %s, 'doing') RETURNING id",
        ('{"event_id": "00000000-0000-0000-0000-000000000001"}',),
    )

    retried = await retry_stalled(jobs.queue)
    await jobs.work()

    assert retried == 1
    # The event no longer exists, so the job had nothing to do, and succeeded.
    assert fetch_all(
        company.owner_url,
        "SELECT status::text FROM procrastinate.procrastinate_jobs WHERE id = %s",
        (job_id,),
    ) == [("succeeded",)]


async def test_a_stalled_job_is_due_again_by_the_databases_clock_not_this_ones(
    company: Database, jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    ((job_id,),) = fetch_all(
        company.owner_url,
        "INSERT INTO procrastinate.procrastinate_jobs (queue_name, task_name, args, status) "
        "VALUES ('events', 'verve.notify', %s, 'doing') RETURNING id",
        ('{"event_id": "00000000-0000-0000-0000-000000000002"}',),
    )
    # This process's clock runs an hour ahead of the database's.
    monkeypatch.setattr(
        procrastinate_utils, "utcnow", lambda: datetime.now(UTC) + timedelta(hours=1)
    )

    retried = await retry_stalled(jobs.queue)
    await jobs.work()

    assert retried == 1
    assert fetch_all(
        company.owner_url,
        "SELECT status::text FROM procrastinate.procrastinate_jobs WHERE id = %s",
        (job_id,),
    ) == [("succeeded",)]


async def test_a_periodic_job_is_deferred_once_per_tick_and_runs_on_the_worker(
    company: Database, jobs: Jobs
) -> None:
    task = jobs.queue.tasks["verve.remind_approvals"]
    tick = int(NOW.timestamp())
    job = task.configure(task_kwargs={"timestamp": tick}).job

    # Two workers reaching the same tick: the second finds the job already deferred.
    deferred = [
        await jobs.queue.job_manager.defer_periodic_job(job, "verve.remind_approvals", tick)
        for _ in range(2)
    ]
    await jobs.work("schedule")

    assert deferred[0] is not None
    assert deferred[1] is None
    assert fetch_all(
        company.owner_url,
        "SELECT status::text FROM procrastinate.procrastinate_jobs WHERE id = %s",
        (deferred[0],),
    ) == [("succeeded",)]
    # Due within a day: Harrison's, Isaac's and Shaurya's approvals and the job opening waiting
    # for approval.
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.domain_events WHERE topic = 'approval.reminder'",
    ) == [(4,)]
