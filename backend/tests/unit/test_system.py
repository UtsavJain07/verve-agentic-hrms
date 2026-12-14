"""Liveness, readiness and metadata, with the database and Redis replaced by fakes."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from testkit import AppRunner, LogCapture, SettingsMaker
from verve import __version__
from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import LlmMode, RecordSource
from verve.core.redis import RedisPing, RedisStatus
from verve.main import create_app
from verve.modules.system import service
from verve.modules.system.schemas import CheckStatus, ReadyResponse, ReadyStatus
from verve.modules.system.service import Heartbeats, RoleFlags

HEAD = "0002"
KNOWN = frozenset({"0001", "0002"})
SAFE_ROLE = RoleFlags("verve_app", is_superuser=False, bypasses_rls=False)
SLOW_SECONDS = 5.0
# The frozen clock's start: 10:00 in Kolkata on the anchor date.
NOW = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)


@dataclass
class FakeDatabase:
    """A `ReadinessDatabase` whose answers, failures and delays a test chooses."""

    flags: RoleFlags = SAFE_ROLE
    revision: str | None = HEAD
    role_error: Exception | None = None
    revision_error: Exception | None = None
    role_delay: float = 0.0
    revision_delay: float = 0.0
    last_heartbeat: datetime | None = NOW - timedelta(seconds=10)
    heartbeat_error: Exception | None = None
    heartbeat_delay: float = 0.0

    async def role_flags(self) -> RoleFlags:
        await asyncio.sleep(self.role_delay)
        if self.role_error is not None:
            raise self.role_error
        return self.flags

    async def current_revision(self) -> str | None:
        await asyncio.sleep(self.revision_delay)
        if self.revision_error is not None:
            raise self.revision_error
        return self.revision

    async def heartbeats(self, since: datetime) -> Heartbeats:
        await asyncio.sleep(self.heartbeat_delay)
        if self.heartbeat_error is not None:
            raise self.heartbeat_error
        live = self.last_heartbeat is not None and self.last_heartbeat >= since
        return Heartbeats(last=self.last_heartbeat, live_workers=int(live))


@dataclass
class FakeRedis:
    """A `RedisProbe` that reports a fixed status."""

    status: RedisStatus = RedisStatus.DISABLED

    async def ping(self) -> RedisPing:
        if self.status is RedisStatus.DISABLED:
            return RedisPing(self.status, None, "not configured")
        detail = None if self.status is RedisStatus.OK else "unreachable"
        return RedisPing(self.status, 0.4, detail)


@pytest.fixture
def short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "DATABASE_TIMEOUT_SECONDS", 0.01)


async def readiness(
    database: FakeDatabase | None, redis: RedisStatus = RedisStatus.DISABLED
) -> ReadyResponse:
    return await service.check_readiness(
        database=database,
        redis=FakeRedis(redis),
        clock=FrozenClock(date(2026, 10, 26)),
        head=HEAD,
        known_revisions=KNOWN,
    )


async def test_live_answers_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_without_a_database_is_not_ready(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checked_at": "2026-10-26T04:30:00.000Z",
        "checks": {
            "database": {"status": "error", "latency_ms": None, "detail": "not configured"},
            "migrations": {
                "status": "unknown",
                "latency_ms": None,
                "detail": "database unavailable",
                "current": None,
                "head": "0022",
            },
            "redis": {"status": "disabled", "latency_ms": None, "detail": "not configured"},
            "jobs": {
                "status": "unknown",
                "latency_ms": None,
                "detail": "database unavailable",
                "last_heartbeat_at": None,
                "workers": 0,
            },
        },
    }


async def test_meta_describes_the_build_and_the_frozen_clock(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/meta")

    assert response.status_code == 200
    assert response.json() == {
        "name": "Verve",
        "version": __version__,
        "commit": "unknown",
        "profile": "test",
        "llm_mode": "live",
        "api_version": "v1",
        "clock": {
            "frozen": True,
            "now": "2026-10-26T04:30:00.000Z",
            "today": "2026-10-26",
            "timezone": "Asia/Kolkata",
        },
        "ai": {"mode": "live", "record_source": "live", "reranker_enabled": True},
    }


async def test_meta_in_dev_shows_real_time_and_the_commit(
    make_settings: SettingsMaker, run_app: AppRunner
) -> None:
    app = create_app(make_settings(app_commit="abc1234", llm_mode=LlmMode.FAKE))

    async with run_app(app) as client:
        body = (await client.get("/api/v1/meta")).json()

    assert body["commit"] == "abc1234"
    assert body["profile"] == "dev"
    assert body["llm_mode"] == "fake"
    assert body["clock"]["frozen"] is False
    assert body["clock"]["now"].endswith("Z")


@pytest.mark.parametrize(
    ("values", "ai"),
    [
        (
            {"llm_mode": LlmMode.FAKE},
            {"mode": "fake", "record_source": "live", "reranker_enabled": True},
        ),
        (
            {
                "llm_mode": LlmMode.REPLAY_OR_RECORD,
                "llm_record_source": RecordSource.FAKE,
                "app_anchor_date": date(2026, 10, 26),
                "reranker_enabled": False,
            },
            {"mode": "replay_or_record", "record_source": "fake", "reranker_enabled": False},
        ),
    ],
    ids=["demo-models", "recording-from-the-fake"],
)
async def test_meta_says_how_the_ai_features_reach_their_models(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    values: dict[str, object],
    ai: dict[str, object],
) -> None:
    app = create_app(make_settings(**values))

    async with run_app(app) as client:
        body = (await client.get("/api/v1/meta")).json()

    assert body["ai"] == ai
    assert body["llm_mode"] == ai["mode"]


def test_build_meta_reports_a_real_clock_as_not_frozen(make_settings: SettingsMaker) -> None:
    meta = service.build_meta(make_settings(), SystemClock())

    assert not meta.clock.frozen
    assert meta.clock.timezone == "Asia/Kolkata"


async def test_ready_with_a_safe_role_at_the_head_revision() -> None:
    report = await readiness(FakeDatabase())

    assert report.status is ReadyStatus.READY
    assert report.checks.database.status is CheckStatus.OK
    assert report.checks.database.detail is None
    assert report.checks.database.latency_ms is not None
    assert report.checks.migrations.status is CheckStatus.OK
    assert report.checks.migrations.current == HEAD
    assert report.checks.migrations.head == HEAD
    assert report.checks.jobs.status is CheckStatus.OK
    assert report.checks.jobs.detail is None
    assert report.checks.jobs.workers == 1
    assert report.checks.jobs.last_heartbeat_at == NOW - timedelta(seconds=10)


@pytest.mark.parametrize(
    ("last_heartbeat", "detail"),
    [(None, "no worker running"), (NOW - timedelta(seconds=61), "worker heartbeat stale")],
    ids=["never", "stale"],
)
async def test_a_missing_worker_only_degrades_readiness(
    last_heartbeat: datetime | None, detail: str
) -> None:
    report = await readiness(FakeDatabase(last_heartbeat=last_heartbeat))

    assert report.status is ReadyStatus.DEGRADED
    assert report.checks.database.status is CheckStatus.OK
    assert report.checks.jobs.status is CheckStatus.DEGRADED
    assert report.checks.jobs.detail == detail
    assert report.checks.jobs.last_heartbeat_at == last_heartbeat
    assert report.checks.jobs.workers == 0


async def test_a_heartbeat_exactly_a_minute_old_still_counts() -> None:
    report = await readiness(FakeDatabase(last_heartbeat=NOW - timedelta(seconds=60)))

    assert report.status is ReadyStatus.READY
    assert report.checks.jobs.status is CheckStatus.OK


async def test_a_failing_jobs_check_is_unknown_and_only_degrades(logs: LogCapture) -> None:
    error = OperationalError("SELECT max(last_heartbeat)", {}, OSError("reset by peer"))

    report = await readiness(FakeDatabase(heartbeat_error=error))

    assert report.status is ReadyStatus.DEGRADED
    assert report.checks.jobs.status is CheckStatus.UNKNOWN
    assert report.checks.jobs.detail == "check failed"
    assert "reset by peer" not in report.model_dump_json()
    assert [record["check"] for record in logs.events("readiness_check_failed")] == ["jobs"]


@pytest.mark.usefixtures("short_timeout")
async def test_a_slow_jobs_check_times_out() -> None:
    report = await readiness(FakeDatabase(heartbeat_delay=SLOW_SECONDS))

    assert report.status is ReadyStatus.DEGRADED
    assert report.checks.jobs.status is CheckStatus.UNKNOWN
    assert report.checks.jobs.detail == "timed out"


async def test_a_missing_worker_never_hides_a_database_problem() -> None:
    report = await readiness(FakeDatabase(revision=None, last_heartbeat=None))

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.jobs.status is CheckStatus.DEGRADED


@pytest.mark.parametrize(
    ("redis", "status"),
    [
        (RedisStatus.OK, ReadyStatus.READY),
        (RedisStatus.DISABLED, ReadyStatus.READY),
        (RedisStatus.ERROR, ReadyStatus.DEGRADED),
    ],
)
async def test_redis_only_degrades_readiness(redis: RedisStatus, status: ReadyStatus) -> None:
    report = await readiness(FakeDatabase(), redis)

    assert report.status is status
    assert report.checks.redis.status == redis.value


@pytest.mark.parametrize(
    "flags",
    [
        RoleFlags("postgres", is_superuser=True, bypasses_rls=True),
        RoleFlags("verve_app", is_superuser=False, bypasses_rls=True),
    ],
)
async def test_an_unsafe_role_is_not_ready(flags: RoleFlags, logs: LogCapture) -> None:
    report = await readiness(FakeDatabase(flags=flags))

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.database.status is CheckStatus.ERROR
    assert report.checks.database.detail == "unsafe role"
    assert report.checks.migrations.status is CheckStatus.OK
    (record,) = logs.events("readiness_unsafe_role")
    assert record["role"] == flags.role_name


@pytest.mark.parametrize(
    "error",
    [ConnectionRefusedError("refused"), OperationalError("SELECT 1", {}, OSError("refused"))],
    ids=["os-error", "sqlalchemy-error"],
)
async def test_an_unreachable_database_is_not_ready(error: Exception) -> None:
    report = await readiness(FakeDatabase(role_error=error))

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.database.detail == "unreachable"
    assert report.checks.migrations.status is CheckStatus.UNKNOWN
    assert report.checks.migrations.detail == "database unavailable"
    assert report.checks.jobs.status is CheckStatus.UNKNOWN
    assert report.checks.jobs.detail == "database unavailable"
    assert "refused" not in report.model_dump_json()


@pytest.mark.usefixtures("short_timeout")
async def test_a_slow_database_times_out() -> None:
    report = await readiness(FakeDatabase(role_delay=SLOW_SECONDS))

    assert report.checks.database.status is CheckStatus.ERROR
    assert report.checks.database.detail == "timed out"
    assert report.checks.migrations.status is CheckStatus.UNKNOWN


@pytest.mark.parametrize(
    ("revision", "status", "detail"),
    [
        (None, CheckStatus.PENDING, "migrations pending"),
        ("0001", CheckStatus.PENDING, "migrations pending"),
        ("9999", CheckStatus.ERROR, "unknown revision"),
    ],
)
async def test_a_database_off_the_head_revision_is_not_ready(
    revision: str | None, status: CheckStatus, detail: str
) -> None:
    report = await readiness(FakeDatabase(revision=revision))

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.database.status is CheckStatus.OK
    assert report.checks.migrations.status is status
    assert report.checks.migrations.detail == detail
    assert report.checks.migrations.current == revision


async def test_a_failing_migrations_check_is_not_ready(logs: LogCapture) -> None:
    error = OperationalError("SELECT version_num", {}, OSError("reset by peer"))

    report = await readiness(FakeDatabase(revision_error=error))

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.migrations.status is CheckStatus.ERROR
    assert report.checks.migrations.detail == "check failed"
    assert [record["check"] for record in logs.events("readiness_check_failed")] == ["migrations"]


@pytest.mark.usefixtures("short_timeout")
async def test_a_slow_migrations_check_times_out() -> None:
    report = await readiness(FakeDatabase(revision_delay=SLOW_SECONDS))

    assert report.checks.migrations.status is CheckStatus.ERROR
    assert report.checks.migrations.detail == "timed out"


async def test_no_database_is_not_ready() -> None:
    report = await readiness(None, RedisStatus.OK)

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.database.detail == "not configured"
    assert report.checks.migrations.status is CheckStatus.UNKNOWN


async def test_checked_at_comes_from_the_clock() -> None:
    report = await readiness(FakeDatabase())

    assert report.model_dump(mode="json")["checked_at"] == "2026-10-26T04:30:00.000Z"
