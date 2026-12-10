"""Fixtures for tests against real PostgreSQL 18 (with pgvector) and Redis servers.

Set `VERVE_TEST_ADMIN_URL` (a superuser URL) and `VERVE_TEST_REDIS_URL` to use servers you run,
as CI may; otherwise throwaway containers are started. Tests connect to nothing else. The roles
are server-wide, so they get fresh random passwords; every database the tests use is created for
the run and dropped afterwards.
"""

import os
import secrets
from collections.abc import Iterator
from typing import Final

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from testkit.databases import Database, Roles, create_database, drop_database, set_role_passwords
from verve.ops.migrations import run_migrations

POSTGRES_IMAGE: Final = "pgvector/pgvector:pg18"
REDIS_IMAGE: Final = "redis:8-alpine"
REDIS_PORT: Final = 6379


@pytest.fixture(scope="session")
def admin_url() -> Iterator[str]:
    """Superuser URL of the test PostgreSQL server."""
    url = os.environ.get("VERVE_TEST_ADMIN_URL")
    if url:
        yield url
        return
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
