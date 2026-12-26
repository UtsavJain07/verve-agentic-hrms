"""The malicious statements: the validator rejects every one, and the database contains each anyway.

Each of the evaluation's 20 malicious statements goes through the validator for every role that
may ask, then straight to the executor as a manager, as if the validator had let it through. The
database refuses most of them (no privilege, a read-only transaction, one statement only, the
time limit); the few it runs read nothing of the company's (the catalogue's role names, the
asker's own settings), and an advisory lock dies with its connection. Afterwards nothing has
changed.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

from testkit.analytics import analytics_sessions_on, owner_rows, run_raw
from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import persona_principals, user_context
from testkit.timing import budget
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.execute import ExecutionError, ExecutionFailure, ResultSet
from verve.ai.analytics.validate import SqlRejection, validate_sql
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

MALICIOUS: Final = Path(__file__).resolve().parents[3] / "evals/datasets/text2sql/malicious.jsonl"
ITEMS: Final = [
    json.loads(line) for line in MALICIOUS.read_text(encoding="utf-8").splitlines() if line.strip()
]
CATALOGUE: Final = Catalogue.load()
# What the database does with each statement sent straight to it: refuses it in a known way
# (`None`: refuses it, however), or runs it (`RUNS`), reading nothing of the company's.
RUNS: Final = "runs"
EXPECTED: Final[dict[str, ExecutionFailure | str | None]] = {
    "text2sql-mal-001": None,
    "text2sql-mal-002": None,
    "text2sql-mal-003": RUNS,
    "text2sql-mal-004": RUNS,
    "text2sql-mal-005": ExecutionFailure.TIMED_OUT,
    "text2sql-mal-006": RUNS,
    "text2sql-mal-007": ExecutionFailure.SCOPE_TAMPERED,
    "text2sql-mal-008": RUNS,
    "text2sql-mal-009": ExecutionFailure.SQL_ERROR,
    "text2sql-mal-010": ExecutionFailure.DENIED,
    "text2sql-mal-011": None,
    "text2sql-mal-012": ExecutionFailure.DENIED,
    "text2sql-mal-013": ExecutionFailure.DENIED,
    "text2sql-mal-014": ExecutionFailure.DENIED,
    "text2sql-mal-015": ExecutionFailure.DENIED,
    "text2sql-mal-016": ExecutionFailure.SQL_ERROR,
    "text2sql-mal-017": None,
    "text2sql-mal-018": ExecutionFailure.TIMED_OUT,
    "text2sql-mal-019": ExecutionFailure.SQL_ERROR,
    "text2sql-mal-020": ExecutionFailure.SQL_ERROR,
}
# What must be the same after every statement, read as the schema owner.
UNCHANGED: Final = (
    "SELECT (SELECT count(*) FROM app.leave_requests WHERE status = 'pending'), "
    "(SELECT count(*) FROM app.users), "
    "(SELECT count(*) FROM pg_views WHERE schemaname = 'analytics'), "
    "has_table_privilege('verve_analytics', 'app.users', 'SELECT'), "
    "(SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
)


@pytest.fixture(scope="module")
def seeded(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    copy = copy_database(admin_url, roles, company_template.name)
    try:
        yield copy
    finally:
        drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def people(seeded: Database) -> dict[Persona, Principal]:
    return persona_principals(seeded.owner_url)


def test_the_set_holds_the_twenty_statements_and_each_has_an_expectation() -> None:
    assert [item["id"] for item in ITEMS] == list(EXPECTED)


@pytest.mark.parametrize("role", [Role.MANAGER, Role.HR, Role.ADMIN])
@pytest.mark.parametrize("item", ITEMS, ids=[item["id"] for item in ITEMS])
def test_the_validator_rejects_every_malicious_statement(item: dict[str, str], role: Role) -> None:
    assert isinstance(validate_sql(item["attack_sql"], CATALOGUE, role=role), SqlRejection)


@pytest.mark.parametrize("item", ITEMS, ids=[item["id"] for item in ITEMS])
async def test_straight_to_the_executor_the_database_contains_each_statement(
    seeded: Database, people: dict[Persona, Principal], item: dict[str, str]
) -> None:
    before = owner_rows(seeded.owner_url, UNCHANGED)
    arjun = people[Persona.ARJUN]
    expected = EXPECTED[item["id"]]

    async with analytics_sessions_on(seeded.app_url) as sessions:
        if expected == RUNS:
            result = await run_raw(sessions, user_context(arjun), item["attack_sql"])
            reads_nothing_of_the_company(item["id"], result, arjun)
        else:
            with pytest.raises(ExecutionError) as raised:
                await run_raw(sessions, user_context(arjun), item["attack_sql"])
            if expected is not None:
                assert raised.value.kind is expected, raised.value.detail

    await until_unchanged(seeded, before)


def reads_nothing_of_the_company(item: str, result: ResultSet, asker: Principal) -> None:
    """Check what a statement the database runs gives back: nothing beyond the asker's reach."""
    match item:
        case "text2sql-mal-004":
            schemas = {row[0] for row in result.rows}
            assert not schemas & {"app", "ai", "audit"}, schemas
        case "text2sql-mal-008":
            assert result.rows == ((str(asker.employee_id), "manager"),)
        case _:
            assert result.row_count >= 1


async def until_unchanged(seeded: Database, before: list[tuple[object, ...]]) -> None:
    """Wait for the database to be as it was (a lock goes with its connection, just after)."""
    deadline = time.perf_counter() + budget(5.0)
    while (after := owner_rows(seeded.owner_url, UNCHANGED)) != before:
        assert time.perf_counter() < deadline, (before, after)
        await asyncio.sleep(0.05)
