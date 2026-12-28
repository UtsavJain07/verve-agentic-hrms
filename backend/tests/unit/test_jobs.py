"""The job queue's set-up, the relay's listener and the worker's startup check.

The set-up covers task names, schedules and the times periodic jobs work on.
"""

import asyncio
import contextlib
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

import procrastinate
import psycopg
import pytest
from procrastinate import testing

from testkit import LogCapture
from testkit.ai import fake_gateway
from verve.ai.llm import Gateway
from verve.core.config import AppProfile, WorkerSettings
from verve.jobs import app as jobs_app
from verve.jobs import relay as relay_module
from verve.jobs import schedules
from verve.jobs import worker as worker_module
from verve.jobs.app import (
    CONSUMER_TASKS,
    EVENTS_QUEUE,
    FAIRNESS_AUDIT_TASK,
    KNOWLEDGE_INGEST_TASK,
    PAYROLL_COMPUTE_TASK,
    RESUME_EXTRACT_TASK,
    RETRY_STALLED_TASK,
    SCHEDULE_QUEUE,
    SCHEDULES,
    SCREEN_TASK,
    fairness_audit_task,
    knowledge_ingest_task,
    make_job_app,
    payroll_compute_task,
    periodic_task,
    register_tasks,
    resume_extract_task,
    retry_stalled,
    schedule_tasks,
    screen_task,
)
from verve.jobs.deps import DEPS_KEY, JobDeps, scheduled_time
from verve.jobs.relay import Relay, _wait_any
from verve.jobs.schedules import Pruned, local_date
from verve.jobs.worker import WorkerStartupError, load_rules, run_worker
from verve.modules.events.models import Topic
from verve.modules.events.service import NOTIFIED_TOPICS, Consumer, consumers_of
from verve.modules.files.storage import PostgresStorage
from verve.modules.knowledge import ingest
from verve.modules.payroll import compute
from verve.modules.payroll.rules import load_rules_dir
from verve.modules.recruiting import fairness, resumes, screening

# 00:05 in Kolkata on 1 November is 18:35 UTC on 31 October.
JUST_AFTER_MIDNIGHT: Final = datetime(2026, 10, 31, 18, 35, tzinfo=UTC)
# The topics that only start a job, and that nobody hears of.
INTERNAL_TOPICS: Final = {
    Topic.PAYROLL_COMPUTE_REQUESTED,
    Topic.RESUME_UPLOADED,
    Topic.DOCUMENT_UPLOADED,
    Topic.SCREENING_REQUESTED,
    Topic.FAIRNESS_AUDIT_REQUESTED,
}


def test_periodic_jobs_work_on_the_company_date_of_their_scheduled_time() -> None:
    assert scheduled_time(int(JUST_AFTER_MIDNIGHT.timestamp())) == JUST_AFTER_MIDNIGHT
    assert local_date(JUST_AFTER_MIDNIGHT) == date(2026, 11, 1)
    assert local_date(JUST_AFTER_MIDNIGHT - timedelta(minutes=40)) == date(2026, 10, 31)


def test_every_schedule_is_a_valid_cron_with_a_unique_name() -> None:
    names = [schedule.name for schedule in SCHEDULES]

    assert len(set(names)) == len(names)
    assert all(name.startswith("verve.") for name in names)
    assert all(len(schedule.cron.split()) == 5 for schedule in SCHEDULES)


def test_payroll_compute_requests_go_to_the_compute_job_only() -> None:
    assert consumers_of(Topic.PAYROLL_COMPUTE_REQUESTED) == (Consumer.PAYROLL_COMPUTE,)
    assert (
        CONSUMER_TASKS[Consumer.PAYROLL_COMPUTE] == PAYROLL_COMPUTE_TASK == "verve.payroll_compute"
    )
    assert Topic.PAYROLL_COMPUTE_REQUESTED not in NOTIFIED_TOPICS
    for topic in NOTIFIED_TOPICS:
        assert consumers_of(topic) == (Consumer.NOTIFY, Consumer.EMAIL)
    assert set(NOTIFIED_TOPICS) == set(Topic) - INTERNAL_TOPICS


def test_uploaded_resumes_go_to_the_extraction_job_only() -> None:
    assert consumers_of(Topic.RESUME_UPLOADED) == (Consumer.RESUME_EXTRACT,)
    assert CONSUMER_TASKS[Consumer.RESUME_EXTRACT] == RESUME_EXTRACT_TASK == "verve.resume_extract"
    assert Topic.RESUME_UPLOADED not in NOTIFIED_TOPICS


def test_uploaded_documents_go_to_the_ingestion_job_only() -> None:
    assert consumers_of(Topic.DOCUMENT_UPLOADED) == (Consumer.KNOWLEDGE_INGEST,)
    assert (
        CONSUMER_TASKS[Consumer.KNOWLEDGE_INGEST]
        == KNOWLEDGE_INGEST_TASK
        == "verve.knowledge_ingest"
    )
    assert Topic.DOCUMENT_UPLOADED not in NOTIFIED_TOPICS
    # The uploader hears that the version was ingested, by notification and email.
    assert consumers_of(Topic.DOCUMENT_INGESTED) == (Consumer.NOTIFY, Consumer.EMAIL)


def test_screening_requests_go_to_the_screening_job_only() -> None:
    assert consumers_of(Topic.SCREENING_REQUESTED) == (Consumer.SCREEN,)
    assert CONSUMER_TASKS[Consumer.SCREEN] == SCREEN_TASK == "verve.screen"
    assert Topic.SCREENING_REQUESTED not in NOTIFIED_TOPICS


def test_fairness_audit_requests_go_to_the_audit_job_only() -> None:
    assert consumers_of(Topic.FAIRNESS_AUDIT_REQUESTED) == (Consumer.FAIRNESS_AUDIT,)
    assert CONSUMER_TASKS[Consumer.FAIRNESS_AUDIT] == FAIRNESS_AUDIT_TASK == "verve.fairness_audit"
    assert Topic.FAIRNESS_AUDIT_REQUESTED not in NOTIFIED_TOPICS


def test_there_are_34_topics_and_29_kinds_of_notification() -> None:
    assert (len(Topic), len(NOTIFIED_TOPICS)) == (34, 29)


def test_policy_passages_are_embedded_every_ten_minutes_and_versions_superseded_nightly() -> None:
    by_name = {schedule.name: schedule for schedule in SCHEDULES}

    assert by_name["verve.knowledge_embed"].cron == "*/10 * * * *"
    assert by_name["verve.knowledge_embed"].run is schedules.embed_knowledge
    # 18:55 UTC is 00:25 in Kolkata.
    assert by_name["verve.knowledge_supersede"].cron == "55 18 * * *"
    assert by_name["verve.knowledge_supersede"].run is schedules.supersede_knowledge


def test_announcements_are_published_every_five_minutes() -> None:
    (publisher,) = [s for s in SCHEDULES if s.name == "verve.publish_announcements"]

    assert publisher.cron == "*/5 * * * *"
    assert publisher.run is schedules.publish_announcements


def test_undecided_assistant_proposals_expire_every_hour() -> None:
    (expiry,) = [s for s in SCHEDULES if s.name == "verve.agent_expire"]

    assert expiry.cron == "15 * * * *"
    assert expiry.run is schedules.expire_agent_actions


def test_access_tokens_expire_daily_and_mcp_actions_every_five_minutes() -> None:
    by_name = {schedule.name: schedule for schedule in SCHEDULES}

    assert by_name["verve.expire_access_tokens"].cron == "30 0 * * *"
    assert by_name["verve.expire_access_tokens"].run is schedules.expire_access_tokens
    assert by_name["verve.expire_mcp_actions"].cron == "*/5 * * * *"
    assert by_name["verve.expire_mcp_actions"].run is schedules.expire_mcp_actions


def test_overdue_onboarding_tasks_are_reminded_every_morning() -> None:
    (reminder,) = [s for s in SCHEDULES if s.name == "verve.remind_onboarding"]

    # 04:00 UTC is 09:30 in Kolkata.
    assert reminder.cron == "0 4 * * *"
    assert reminder.run is schedules.remind_onboarding


def in_memory_app() -> procrastinate.App:
    return procrastinate.App(connector=testing.InMemoryConnector())


def test_the_tasks_are_registered_on_their_queues_and_scheduled_on_request() -> None:
    plain, scheduled = in_memory_app(), in_memory_app()

    register_tasks(plain)
    register_tasks(scheduled)
    schedule_tasks(scheduled)

    for consumer_task in CONSUMER_TASKS.values():
        assert plain.tasks[consumer_task].queue == EVENTS_QUEUE
    for schedule in SCHEDULES:
        assert plain.tasks[schedule.name].queue == SCHEDULE_QUEUE
    assert plain.tasks[RETRY_STALLED_TASK].queue == SCHEDULE_QUEUE
    assert not plain.periodic_registry.periodic_tasks
    assert len(scheduled.periodic_registry.periodic_tasks) == len(SCHEDULES) + 1


def test_the_queue_connects_with_a_small_pool_that_starts_empty() -> None:
    app = make_job_app("postgresql://verve_app:secret@db:5432/verve", max_size=3)

    assert app.connector._pool_args["min_size"] == 0  # type: ignore[attr-defined]
    assert app.connector._pool_args["max_size"] == 3  # type: ignore[attr-defined]
    assert app.periodic_registry.periodic_tasks


async def test_a_periodic_task_hands_its_job_the_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run(deps: Any, when: datetime) -> int:
        seen.append((deps, when))
        return 1

    deps = object()
    context: Any = type("Context", (), {})()
    context.additional_context = {DEPS_KEY: deps}
    context.job = type("Job", (), {"task_name": "verve.example"})()
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await periodic_task(run)(context, int(JUST_AFTER_MIDNIGHT.timestamp()))

    assert seen == [(deps, JUST_AFTER_MIDNIGHT)]


async def test_the_compute_task_hands_the_event_to_the_payroll_compute_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run(deps: Any, event_id: uuid.UUID) -> None:
        seen.append((deps, event_id))

    deps, event_id = object(), uuid.uuid4()
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()
    monkeypatch.setattr(compute, "run", run)
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await payroll_compute_task(context, str(event_id))

    assert seen == [(deps, event_id)]


async def test_the_resume_task_hands_the_event_to_the_extraction_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def extract(deps: Any, event_id: uuid.UUID) -> None:
        seen.append((deps, event_id))

    deps, event_id = object(), uuid.uuid4()
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()
    monkeypatch.setattr(resumes, "extract", extract)
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await resume_extract_task(context, str(event_id))

    assert seen == [(deps, event_id)]


async def test_the_ingestion_task_hands_the_event_to_the_ingestion_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run(deps: Any, event_id: uuid.UUID) -> None:
        seen.append((deps, event_id))

    deps, event_id = object(), uuid.uuid4()
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()
    monkeypatch.setattr(ingest, "run", run)
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await knowledge_ingest_task(context, str(event_id))

    assert seen == [(deps, event_id)]


async def test_the_screen_task_hands_the_event_to_the_screening_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run_batch(deps: Any, event_id: uuid.UUID) -> None:
        seen.append((deps, event_id))

    deps, event_id = object(), uuid.uuid4()
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()
    monkeypatch.setattr(screening, "run_batch", run_batch)
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await screen_task(context, str(event_id))

    assert seen == [(deps, event_id)]


async def test_the_fairness_audit_task_hands_the_event_to_the_audit_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run_audit_job(deps: Any, event_id: uuid.UUID) -> None:
        seen.append((deps, event_id))

    deps, event_id = object(), uuid.uuid4()
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()
    monkeypatch.setattr(fairness, "run_audit_job", run_audit_job)
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await fairness_audit_task(context, str(event_id))

    assert seen == [(deps, event_id)]


async def test_the_embedding_job_hands_its_scheduled_time_to_the_ingestion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def embed_pending(deps: Any, when: datetime) -> int:
        seen.append((deps, when))
        return 7

    monkeypatch.setattr(ingest, "embed_pending", embed_pending)
    deps: Any = object()

    assert await schedules.embed_knowledge(deps, JUST_AFTER_MIDNIGHT) == 7
    assert seen == [(deps, JUST_AFTER_MIDNIGHT)]


async def test_the_supersede_job_works_on_the_company_date_of_its_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def apply_effective(session: Any, today: date) -> int:
        seen.append((session, today))
        return 2

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules, "apply_effective", apply_effective)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = object()

    assert await schedules.supersede_knowledge(deps, JUST_AFTER_MIDNIGHT) == 2
    assert seen == [((deps, "knowledge_supersede"), date(2026, 11, 1))]


async def test_the_publisher_publishes_what_is_due_at_its_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def publish_due(session: Any, when: datetime) -> int:
        seen.append((session, when))
        return 2

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules, "publish_due", publish_due)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = object()

    assert await schedules.publish_announcements(deps, JUST_AFTER_MIDNIGHT) == 2
    assert seen == [((deps, "publish_announcements"), JUST_AFTER_MIDNIGHT)]


async def test_the_reminder_reminds_what_is_overdue_at_its_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def remind_overdue(session: Any, when: datetime) -> int:
        seen.append((session, when))
        return 3

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules, "remind_overdue", remind_overdue)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = object()

    assert await schedules.remind_onboarding(deps, JUST_AFTER_MIDNIGHT) == 3
    assert seen == [((deps, "remind_onboarding"), JUST_AFTER_MIDNIGHT)]


async def test_the_expiry_ends_the_proposals_undecided_at_its_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def expire_actions(session: Any, when: datetime) -> int:
        seen.append((session, when))
        return 2

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules, "expire_actions", expire_actions)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = object()

    assert await schedules.expire_agent_actions(deps, JUST_AFTER_MIDNIGHT) == 2
    assert seen == [((deps, "agent_expire"), JUST_AFTER_MIDNIGHT)]


async def test_the_token_expiry_expires_the_tokens_due_at_its_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def expire_tokens(session: Any, when: datetime) -> int:
        seen.append((session, when))
        return 3

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules, "expire_tokens", expire_tokens)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = object()

    assert await schedules.expire_access_tokens(deps, JUST_AFTER_MIDNIGHT) == 3
    assert seen == [((deps, "expire_access_tokens"), JUST_AFTER_MIDNIGHT)]


async def test_the_mcp_expiry_expires_the_actions_due_then_runs_approved_ones_left_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def expire_actions(session: Any, when: datetime) -> int:
        seen.append(("expire", session, when))
        return 1

    async def execute_stale_actions(
        sessions: Any, when: datetime, *, gateway: Any, rules: Any
    ) -> int:
        seen.append(("execute", sessions, when, gateway, rules))
        return 2

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:
        yield (deps, reason)

    monkeypatch.setattr(schedules.mcp_confirm, "expire_actions", expire_actions)
    monkeypatch.setattr(schedules.mcp_confirm, "execute_stale_actions", execute_stale_actions)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = SimpleNamespace(sessions="sessions", gateway="gateway", payroll_rules="rules")

    assert await schedules.expire_mcp_actions(deps, JUST_AFTER_MIDNIGHT) == 3
    assert seen == [
        ("expire", (deps, "expire_mcp_actions"), JUST_AFTER_MIDNIGHT),
        ("execute", "sessions", JUST_AFTER_MIDNIGHT, "gateway", "rules"),
    ]


class Deleted:
    """The result of a statement that deleted some rows."""

    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class Deleting:
    """A session whose every statement deletes one row."""

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Deleted:  # noqa: ARG002
        return Deleted(1)


async def test_the_prune_also_removes_orphan_files_old_conversations_questions_and_mcp_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []
    session = Deleting()

    async def prune_orphans(storage: Any, used: Any, *, before: datetime) -> int:
        seen.append((type(storage), used, before))
        return 4

    async def prune_published(used: Any, cutoff: datetime) -> int:  # noqa: ARG001
        return 2

    async def prune_threads(used: Any, before: datetime) -> int:
        seen.append(("threads", used, before))
        return 3

    async def prune_queries(used: Any, before: datetime) -> int:
        seen.append(("questions", used, before))
        return 5

    async def prune_calls(used: Any, before: datetime) -> int:
        seen.append(("mcp calls", used, before))
        return 6

    async def prune_events(used: Any, before: datetime) -> int:
        seen.append(("guardrail events", used, before))
        return 7

    @contextlib.asynccontextmanager
    async def system(deps: Any, reason: str) -> Any:  # noqa: ARG001
        yield session

    monkeypatch.setattr(PostgresStorage, "prune_orphans", prune_orphans)
    monkeypatch.setattr(schedules, "prune_published", prune_published)
    monkeypatch.setattr(schedules, "prune_threads", prune_threads)
    monkeypatch.setattr(schedules, "prune_queries", prune_queries)
    monkeypatch.setattr(schedules, "prune_calls", prune_calls)
    monkeypatch.setattr(schedules, "prune_events", prune_events)
    monkeypatch.setattr(schedules, "_system", system)
    deps: Any = type("Deps", (), {"thread_retention": timedelta(days=30)})()

    pruned = await schedules.prune(deps, JUST_AFTER_MIDNIGHT)

    assert pruned == Pruned(
        idempotency_keys=1,
        events=2,
        jobs=1,
        files=4,
        llm_calls=1,
        threads=3,
        analytics_queries=5,
        mcp_calls=6,
        guardrail_events=7,
    )
    assert seen == [
        (PostgresStorage, session, JUST_AFTER_MIDNIGHT - timedelta(days=1)),
        ("threads", session, JUST_AFTER_MIDNIGHT - timedelta(days=30)),
        ("questions", session, JUST_AFTER_MIDNIGHT - timedelta(days=90)),
        ("mcp calls", session, JUST_AFTER_MIDNIGHT - timedelta(days=30)),
        ("guardrail events", session, JUST_AFTER_MIDNIGHT - timedelta(days=90)),
    ]


async def test_stalled_jobs_are_put_back_in_the_queue_due_at_the_databases_time() -> None:
    retried: list[Any] = []
    database_now = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)

    class Manager:
        async def get_stalled_jobs(self, seconds_since_heartbeat: float) -> list[str]:
            assert seconds_since_heartbeat == jobs_app.STALLED_AFTER_SECONDS
            return ["first", "second"]

        async def retry_job(self, job: str, retry_at: datetime) -> None:
            retried.append((job, retry_at))

    class Connector:
        async def execute_query_one_async(self, query: str) -> dict[str, datetime]:
            assert query == "SELECT now() AS now"
            return {"now": database_now}

    app: Any = type("App", (), {"job_manager": Manager(), "connector": Connector()})()

    assert await retry_stalled(app) == 2
    assert retried == [("first", database_now), ("second", database_now)]


async def test_without_stalled_jobs_the_database_is_not_asked_the_time() -> None:
    class Manager:
        async def get_stalled_jobs(self, seconds_since_heartbeat: float) -> list[str]:
            assert seconds_since_heartbeat == jobs_app.STALLED_AFTER_SECONDS
            return []

    # No connector at all: reading the database's clock would fail.
    app: Any = type("App", (), {"job_manager": Manager()})()

    assert await retry_stalled(app) == 0


async def test_a_test_may_count_jobs_as_stalled_sooner() -> None:
    asked: list[float] = []

    class Manager:
        async def get_stalled_jobs(self, seconds_since_heartbeat: float) -> list[str]:
            asked.append(seconds_since_heartbeat)
            return []

    app: Any = type("App", (), {"job_manager": Manager()})()

    assert await retry_stalled(app, seconds_since_heartbeat=2) == 0
    assert asked == [2]


class RecordedRuns:
    """Stands for the metrics: notes each job run it is told of."""

    def __init__(self) -> None:
        self.runs: list[tuple[str, str]] = []
        self.seconds: list[float] = []

    def job_run(self, task: str, outcome: str, seconds: float) -> None:
        self.runs.append((task, outcome))
        self.seconds.append(seconds)


async def test_each_task_run_is_counted_with_its_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded = RecordedRuns()
    monkeypatch.setattr(jobs_app, "metrics", lambda: recorded)

    async def works(context: Any, event_id: str) -> None:
        del context, event_id

    async def fails(context: Any, event_id: str) -> None:
        del context, event_id
        raise RuntimeError

    await jobs_app.measured("verve.works")(works)(object(), "1")
    with pytest.raises(RuntimeError):
        await jobs_app.measured("verve.fails")(fails)(object(), "1")

    assert recorded.runs == [
        ("verve.works", jobs_app.JOB_SUCCEEDED),
        ("verve.fails", jobs_app.JOB_FAILED),
    ]
    assert all(seconds >= 0 for seconds in recorded.seconds)
    assert jobs_app.measured("verve.works")(works).__name__ == "works"


async def test_the_relay_waits_for_a_wake_up_a_stop_or_the_sweep() -> None:
    wake, stop = asyncio.Event(), asyncio.Event()

    await _wait_any(wake, stop, 0.01)
    wake.set()
    await asyncio.wait_for(_wait_any(wake, stop, 60), timeout=1)
    wake.clear()
    stop.set()
    await asyncio.wait_for(_wait_any(wake, stop, 60), timeout=1)


async def test_a_failed_relay_pass_is_logged_and_the_relay_carries_on(
    monkeypatch: pytest.MonkeyPatch, logs: LogCapture
) -> None:
    relay = Relay(sessions=None, job_app=None, sweep_seconds=0.01)  # type: ignore[arg-type]
    stop = asyncio.Event()
    passes = 0

    async def drain() -> int:
        nonlocal passes
        passes += 1
        if passes == 1:
            raise OSError("database unreachable")
        stop.set()
        return 0

    monkeypatch.setattr(relay, "drain", drain)
    await asyncio.wait_for(relay.run(stop), timeout=5)

    assert passes == 2
    (failed,) = logs.events("relay_pass_failed")
    assert failed["level"] == "error"


async def test_a_relay_whose_listening_connection_fails_keeps_trying(
    monkeypatch: pytest.MonkeyPatch, logs: LogCapture
) -> None:
    relay = Relay(
        sessions=None,  # type: ignore[arg-type]
        job_app=None,  # type: ignore[arg-type]
        listen_url="postgresql://nobody@127.0.0.1:1/verve",
    )
    monkeypatch.setattr(relay_module, "RECONNECT_SECONDS", 0.01)
    attempts = 0
    retried = asyncio.Event()

    async def connect(*_: object, **__: object) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            retried.set()
        # Name resolution and sockets fail with OSError rather than a driver error.
        raise OSError("Network is unreachable")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    listener = asyncio.create_task(relay._listen())
    try:
        await asyncio.wait_for(retried.wait(), timeout=5)
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener

    assert attempts >= 2
    lost = logs.events("relay_listen_lost")
    assert len(lost) >= 1
    assert {(event["level"], event["error"]) for event in lost} == {("warning", "OSError")}


async def test_the_worker_does_not_start_while_its_database_is_unreachable(
    logs: LogCapture,
) -> None:
    password = secrets.token_hex(8)
    # Nothing listens on port 1, so the connection is refused at once.
    settings = WorkerSettings(
        _env_file=None,
        database_url=f"postgresql://verve_app:{password}@127.0.0.1:1/verve",
        app_profile=AppProfile.TEST,
        app_anchor_date=date(2026, 10, 26),
    )

    with pytest.raises(WorkerStartupError, match="The database of DATABASE_URL cannot be reached"):
        await run_worker(settings)

    (unreachable,) = logs.events("worker_database_unreachable")
    assert (unreachable["level"], unreachable["setting"], unreachable["error"]) == (
        "error",
        "DATABASE_URL",
        "OperationalError",
    )
    assert password not in logs.text
    assert not logs.events("worker_started")


def worker_settings(**values: Any) -> WorkerSettings:
    return WorkerSettings(
        _env_file=None,
        database_url=f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve",
        app_profile=AppProfile.TEST,
        app_anchor_date=date(2026, 10, 26),
        **values,
    )


async def test_the_worker_does_not_start_with_an_invalid_rules_file(
    logs: LogCapture, tmp_path: Path
) -> None:
    (tmp_path / "FY2026-27.yaml").write_text("fy: [2026-27\n", encoding="utf-8")

    with pytest.raises(WorkerStartupError, match=r"FY2026-27\.yaml"):
        await run_worker(worker_settings(payroll_rules_dir=tmp_path))

    (invalid,) = logs.events("payroll_rules_invalid")
    assert (invalid["level"], invalid["folder"]) == ("critical", str(tmp_path))
    # Refused before it connects anywhere.
    assert not logs.events("worker_database_unreachable")
    assert not logs.events("worker_started")


def test_the_worker_loads_the_payroll_rules_of_its_folder(tmp_path: Path) -> None:
    assert load_rules(worker_settings(payroll_rules_dir=tmp_path)).years == ()


def test_job_dependencies_are_found_in_the_job_context(tmp_path: Path) -> None:
    deps = JobDeps(
        sessions=None,  # type: ignore[arg-type]
        broker=None,  # type: ignore[arg-type]
        clock=None,  # type: ignore[arg-type]
        payroll_rules=load_rules_dir(tmp_path),
        gateway=fake_gateway(),
    )
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()

    assert jobs_app.deps_of(context) is deps
    # Conversations are kept 90 days unless the worker's settings say otherwise.
    assert deps.thread_retention == timedelta(days=90)


class StartedQueue:
    """Stands for the job queue: opens at once, and its worker returns as soon as it starts."""

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []

    def open_async(self) -> contextlib.nullcontext[None]:
        return contextlib.nullcontext()

    async def run_worker_async(self, **options: Any) -> None:
        self.runs.append(options)


class IdleRelay:
    """Stands for the relay: waits until the worker stops it."""

    def __init__(self, *_: object, **__: object) -> None:
        pass

    async def run(self, stop: asyncio.Event) -> None:
        await stop.wait()


async def test_the_worker_hands_its_jobs_a_gateway_and_closes_it_when_it_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway, queue = Gateway.fake(), StartedQueue()
    closed: list[bool] = []
    built: list[tuple[WorkerSettings, dict[str, Any]]] = []
    periodic: list[bool] = []

    async def close() -> None:
        closed.append(True)

    def from_settings(settings: WorkerSettings, **parts: Any) -> Gateway:
        built.append((settings, parts))
        return gateway

    def job_app(url: str, *, max_size: int, scheduled: bool = True) -> Any:  # noqa: ARG001
        periodic.append(scheduled)
        return queue

    async def safe_roles(settings: WorkerSettings) -> None:
        pass

    monkeypatch.setattr(gateway, "aclose", close)
    monkeypatch.setattr(worker_module, "gateway_from_settings", from_settings)
    monkeypatch.setattr(worker_module, "make_job_app", job_app)
    monkeypatch.setattr(worker_module, "refuse_unsafe_roles", safe_roles)
    monkeypatch.setattr(worker_module, "Relay", IdleRelay)
    settings = worker_settings(agent_thread_retention_days=30)

    await run_worker(settings)

    (options,) = queue.runs
    deps = options["additional_context"][DEPS_KEY]
    assert deps.gateway is gateway
    assert deps.thread_retention == timedelta(days=30)
    ((used_settings, parts),) = built
    assert used_settings is settings
    assert parts["sessions"] is deps.sessions
    assert parts["redis"] is not None
    assert closed == [True]
    # The test profile freezes the clock, and a frozen worker defers no periodic job.
    assert periodic == [False]


class RecordedTracing:
    """Stands for the worker's tracing: notes when it shuts down."""

    def __init__(self, order: list[str]) -> None:
        self.order = order

    def shutdown(self) -> None:
        self.order.append("tracing shut down")


async def test_the_worker_traces_from_before_its_gateway_and_shuts_tracing_down_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = Gateway.fake()
    order: list[str] = []
    configured: list[tuple[WorkerSettings, str]] = []

    def tracing(settings: WorkerSettings, service: str) -> RecordedTracing:
        configured.append((settings, service))
        order.append("tracing configured")
        return RecordedTracing(order)

    def from_settings(settings: WorkerSettings, **parts: Any) -> Gateway:  # noqa: ARG001
        order.append("gateway built")
        return gateway

    async def close() -> None:
        order.append("gateway closed")

    async def safe_roles(settings: WorkerSettings) -> None:
        pass

    monkeypatch.setattr(gateway, "aclose", close)
    monkeypatch.setattr(worker_module, "configure_tracing", tracing)
    monkeypatch.setattr(worker_module, "gateway_from_settings", from_settings)
    monkeypatch.setattr(worker_module, "make_job_app", lambda *_, **__: StartedQueue())
    monkeypatch.setattr(worker_module, "refuse_unsafe_roles", safe_roles)
    monkeypatch.setattr(worker_module, "Relay", IdleRelay)
    settings = worker_settings()

    await run_worker(settings)

    assert configured == [(settings, "verve-worker")]
    assert order == ["tracing configured", "gateway built", "gateway closed", "tracing shut down"]
