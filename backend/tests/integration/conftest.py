"""Fixtures for tests against real PostgreSQL 18 (with pgvector) and Redis servers.

Set `VERVE_TEST_ADMIN_URL` (a superuser URL) and `VERVE_TEST_REDIS_URL` to use servers you run,
as CI may; otherwise throwaway containers are started. Tests connect to nothing else. The roles
are server-wide, so they get fresh random passwords; every database the tests use is created for
the run and dropped afterwards.

The demo company is seeded once into a template database; each test that needs it gets its own
copy (`company`), so tests may change data without affecting each other.
"""

import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Final

import httpx
import pytest
from fastapi import FastAPI
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.config import testcontainers_config

from testkit import AppRunner, LogCapture, SettingsMaker, bearer
from testkit.ai import fake_gateway
from testkit.databases import (
    Database,
    Roles,
    copy_database,
    create_database,
    drop_database,
    set_role_passwords,
)
from testkit.jobs import Jobs, company_jobs
from testkit.reaper import hold_reaper
from testkit.rls import persona_principals
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile
from verve.core.security import Principal
from verve.main import create_app
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database

POSTGRES_IMAGE: Final = "pgvector/pgvector:0.8.7-pg18"
# The seeded history leads up to the frozen clock's anchor, "today" in every test.
COMPANY_ANCHOR: Final = load_anchor_date(
    Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml"
)
REDIS_IMAGE: Final = "redis:8-alpine"
REDIS_PORT: Final = 6379

# However pytest ends, even killed with no teardown, Ryuk (the reaper testcontainers starts next
# to the first container) removes this session's containers within seconds. Ryuk reaches Docker
# through a socket mounted into its own container, so the mount must name the socket as the
# Docker daemon sees it: /var/run/docker.sock, on Linux and inside Docker Desktop alike. The
# client's own path on a Mac (~/.docker/run/docker.sock) can't be mounted, and Ryuk would then
# exit without removing anything. TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE still wins (rootless
# Docker needs it). Each fixture that starts a container first calls `hold_reaper`, which makes
# sure Ryuk has acknowledged this session (testcontainers itself never checks).
testcontainers_config.ryuk_docker_socket = os.environ.get(
    "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock"
)


@pytest.fixture(scope="session")
def admin_url() -> Iterator[str]:
    """Superuser URL of the test PostgreSQL server."""
    url = os.environ.get("VERVE_TEST_ADMIN_URL")
    if url:
        yield url
        return
    hold_reaper()
    container = PostgresContainer(
        POSTGRES_IMAGE,
        username="verve_admin",
        password=secrets.token_urlsafe(16),
        dbname="verve_admin",
        driver=None,
    )
    with container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    """URL of the test Redis server."""
    url = os.environ.get("VERVE_TEST_REDIS_URL")
    if url:
        yield url
        return
    hold_reaper()
    with RedisContainer(REDIS_IMAGE) as container:
        host = container.get_container_host_ip()
        yield f"redis://{host}:{container.get_exposed_port(REDIS_PORT)}/0"


@pytest.fixture(scope="session")
def roles(admin_url: str) -> Roles:
    """The four Verve roles, with random passwords for this run."""
    passwords = Roles(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    set_role_passwords(admin_url, passwords)
    return passwords


@pytest.fixture(scope="session")
def database(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A database bootstrapped and migrated to the latest revision, shared by the session."""
    migrated = create_database(admin_url, roles)
    run_migrations(migrated.owner_url)
    yield migrated
    drop_database(admin_url, migrated.name)


@pytest.fixture
def fresh_database(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A bootstrapped database without migrations, for one test."""
    fresh = create_database(admin_url, roles)
    yield fresh
    drop_database(admin_url, fresh.name)


@pytest.fixture
def restore_role_passwords(admin_url: str, roles: Roles) -> Iterator[None]:
    """Give the roles the run's passwords again after a test that changed them."""
    yield
    set_role_passwords(admin_url, roles)


@pytest.fixture(scope="session")
def company_template(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A migrated database holding the seeded demo company. Tests use copies, never this.

    Its policy library is embedded on the fake provider, as every test's gateway is.
    """
    template = create_database(admin_url, roles)
    run_migrations(template.owner_url)
    asyncio.run(
        seed_database(
            template.owner_url,
            seed=DEFAULT_SEED,
            size=DEFAULT_SIZE,
            anchor=COMPANY_ANCHOR,
            gateway=fake_gateway(),
        )
    )
    yield template
    drop_database(admin_url, template.name)


@pytest.fixture
def company(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded demo company, for one test."""
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture
def company_app(make_settings: SettingsMaker, company: Database, logs: LogCapture) -> FastAPI:
    """The API (test profile, frozen clock) on a copy of the demo company, logging into `logs`."""
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=COMPANY_ANCHOR, database_url=company.app_url
    )
    app = create_app(settings)
    logs.start()
    return app


@pytest.fixture
async def api(company_app: FastAPI, run_app: AppRunner) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for `company_app`, with its lifespan running."""
    async with run_app(company_app) as client:
        yield client


@pytest.fixture
def people(company: Database) -> dict[Persona, Principal]:
    """The demo personas, signed in, in the copy of the company."""
    return persona_principals(company.owner_url)


@pytest.fixture
def as_(
    company_app: FastAPI, people: dict[Persona, Principal]
) -> Callable[[Persona], dict[str, str]]:
    """Headers that sign in to `company_app` as a persona: `as_(Persona.PRIYA)`."""

    def headers(persona: Persona) -> dict[str, str]:
        return bearer(company_app, people[persona])

    return headers


@pytest.fixture
async def jobs(company: Database) -> AsyncIterator[Jobs]:
    """The worker's side of the company copy: job dependencies and the queue, as `verve_app`."""
    async with company_jobs(company.app_url) as opened:
        yield opened
