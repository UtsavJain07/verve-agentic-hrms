"""Sign-in limits shared through a real Redis, as between the API's worker processes.

The Redis server is shared by the whole test session and every test's frozen clock reads the same
time, so each test uses its own random account and client IP.
"""

import hashlib
import secrets
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Final

import pytest
from fastapi import FastAPI
from redis.asyncio import Redis

from testkit import AppRunner, SettingsMaker
from testkit.databases import Database
from verve.core.clock import FrozenClock, unix_ms
from verve.core.config import AppProfile
from verve.core.errors import RateLimited
from verve.core.ratelimit import ACCOUNT_FAILURE_LIMIT, LOGIN_IP_LIMIT, LoginLimiter
from verve.core.redis import RedisConnector
from verve.core.security import sign_client_ip
from verve.main import create_app

BFF_KEY: Final = secrets.token_urlsafe(48)


@pytest.fixture
async def connector(redis_url: str) -> AsyncIterator[RedisConnector]:
    redis = RedisConnector(redis_url)
    yield redis
    await redis.aclose()


@pytest.fixture
def client(connector: RedisConnector) -> Redis:
    assert connector.client is not None
    return connector.client


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(date(2026, 10, 26))


@pytest.fixture
def email() -> str:
    return f"user.{secrets.token_hex(4)}@example.com"


@pytest.fixture
def ip() -> str:
    return f"2001:db8::{secrets.token_hex(2)}:{secrets.token_hex(2)}"


def lock_key(email: str) -> str:
    return f"verve:value:login:lock:{hashlib.sha256(email.encode()).hexdigest()}"


async def test_processes_share_the_ip_limit(
    connector: RedisConnector, clock: FrozenClock, ip: str
) -> None:
    first = LoginLimiter.for_redis(connector, clock)
    second = LoginLimiter.for_redis(connector, clock)

    for limiter in [first, second] * (LOGIN_IP_LIMIT // 2) + [first] * (LOGIN_IP_LIMIT % 2):
        await limiter.check_ip(ip)

    with pytest.raises(RateLimited):
        await second.check_ip(ip)


async def test_a_lockout_is_shared_and_kept_under_a_hashed_key(
    connector: RedisConnector, client: Redis, clock: FrozenClock, email: str
) -> None:
    first = LoginLimiter.for_redis(connector, clock)
    second = LoginLimiter.for_redis(connector, clock)

    for _ in range(ACCOUNT_FAILURE_LIMIT):
        await first.record_failure(email)

    with pytest.raises(RateLimited):
        await second.check_account(email)
    until = int(await client.get(lock_key(email)))
    assert until - unix_ms(clock.now()) <= timedelta(minutes=1) // timedelta(milliseconds=1)
    assert 0 < await client.pttl(lock_key(email)) <= 60_000
    # No key names the account in clear text.
    assert await client.keys(f"*{email}*") == []


async def test_a_successful_sign_in_clears_the_shared_lockout(
    connector: RedisConnector, client: Redis, clock: FrozenClock, email: str
) -> None:
    first = LoginLimiter.for_redis(connector, clock)
    second = LoginLimiter.for_redis(connector, clock)
    for _ in range(ACCOUNT_FAILURE_LIMIT):
        await first.record_failure(email)

    await second.record_success(email)

    await first.check_account(email)
    assert await client.exists(lock_key(email)) == 0


async def test_api_workers_share_the_sign_in_limit_through_redis(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    company: Database,
    redis_url: str,
    anchor: date,
    ip: str,
    email: str,
) -> None:
    def worker() -> FastAPI:
        return create_app(
            make_settings(
                app_profile=AppProfile.TEST,
                app_anchor_date=anchor,
                database_url=company.app_url,
                redis_url=redis_url,
                bff_shared_secret=BFF_KEY,
            )
        )

    first, second = worker(), worker()
    # A fresh address: failures of a fixed account would add up over runs against one Redis
    # server and lock the account (an hour's window), whatever this test's IP limit does.
    body = {"email": email, "password": "not the right passphrase"}
    statuses = []
    async with run_app(first) as one, run_app(second) as two:
        for index in range(LOGIN_IP_LIMIT + 1):
            app, client = (first, one) if index % 2 == 0 else (second, two)
            signature = sign_client_ip(ip, secret=BFF_KEY, at=app.state.clock.now())
            headers = {"X-Verve-Client-IP": ip, "X-Verve-Client-IP-Signature": signature}
            response = await client.post("/api/v1/auth/login", json=body, headers=headers)
            statuses.append(response.status_code)

    assert statuses == [401] * LOGIN_IP_LIMIT + [429]
