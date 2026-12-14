"""Row-level security and constraints of the AI usage log, `ai.llm_calls`, by raw SQL.

The seeded company is copied once for this module, with three calls added: Priya's answer, an
embedding of the policy library, and a failed rewrite. Every statement runs in a transaction that
is rolled back, and every context takes turns on one pooled connection, so no context may leak
into the next.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    user_context,
    visible_rows,
)
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

TABLE: Final = "ai.llm_calls"
# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee: Engineering, Bengaluru
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
DIGEST: Final = "ab" * 32
ADDED: Final = {name: uuid.uuid4() for name in ("answer", "embedding", "failed_rewrite")}
# One call of each kind, so every column takes a value somewhere.
ROWS: Final = (
    "INSERT INTO ai.llm_calls (id, created_at, quota_day, operation, purpose, tier, provider, "
    "model, mode, cassette, source, prompt_id, prompt_version, prompt_sha256, budget_class, "
    "tokens_in, tokens_out, items, neurons, latency_ms, first_token_ms, retries, failover_from, "
    "status, error_class, request_sha256, run_id, user_id, cost_equivalent_usd) VALUES "
    "(%(answer)s, now(), '2026-10-26', 'stream', 'answer', 'strong', 'groq', "
    "'qwen/qwen3.8-27b', 'live', 'none', NULL, 'knowledge.answer', 1, %(digest)s, "
    "'interactive', 1200, 180, NULL, NULL, 2400, 600, 1, 'openai/gpt-oss-120b', 'ok', NULL, "
    "%(digest)s, %(run)s, %(priya_user)s, NULL), "
    "(%(embedding)s, now(), '2026-10-26', 'embed', 'ingest', 'embed', 'workers_ai', "
    "'@cf/baai/bge-small-en-v1.5', 'replay_or_record', 'recorded', 'live', NULL, NULL, NULL, "
    "'background', 4000, 0, 12, 7.364, 900, NULL, 0, NULL, 'ok', NULL, NULL, NULL, NULL, "
    "0.000081), "
    "(%(failed_rewrite)s, now(), '2026-10-26', 'chat', 'rewrite', 'fast', NULL, NULL, 'live', "
    "'none', NULL, 'knowledge.rewrite', 1, %(digest)s, 'interactive', 0, 0, NULL, NULL, 3, NULL, "
    "0, NULL, 'error', 'quota_exhausted', NULL, NULL, %(priya_user)s, NULL)",
)
INSERT: Final = (
    "INSERT INTO ai.llm_calls (created_at, quota_day, operation, purpose, mode, cassette, "
    "budget_class, tokens_in, tokens_out, latency_ms, retries, status) VALUES "
    "(now(), '2026-10-26', 'chat', 'answer', 'fake', 'none', 'eval', 1, 1, 1, 0, 'ok')"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # Only the gateway's own system transaction writes the log.
    "add a call": (INSERT, "DDDDDDR"),
    # Nobody rewrites history, not even the system.
    "change a call": (
        "UPDATE ai.llm_calls SET tokens_out = 0 WHERE id = :answer",
        "DDDDDDD",
    ),
    # Only the prune of old rows deletes them.
    "delete a call": ("DELETE FROM ai.llm_calls WHERE id = :answer", "NNNNNNR"),
}

# (statement as the owner, the constraint that refuses it)
VALUES: Final = (
    "(now(), '2026-10-26', %(operation)s, 'answer', 'live', 'none', 'interactive', 1, 1, 1, 0, "
    "%(status)s, %(error_class)s, %(prompt_id)s, %(prompt_version)s, %(prompt_sha256)s, "
    "%(neurons)s, %(tokens_in)s, %(request_sha256)s)"
)
REFUSAL_COLUMNS: Final = (
    "INSERT INTO ai.llm_calls (created_at, quota_day, operation, purpose, mode, cassette, "
    "budget_class, tokens_out, latency_ms, items, retries, status, error_class, prompt_id, "
    "prompt_version, prompt_sha256, neurons, tokens_in, request_sha256) VALUES "
)
GOOD: Final[Mapping[str, Any]] = {
    "operation": "chat",
    "status": "ok",
    "error_class": None,
    "prompt_id": "knowledge.answer",
    "prompt_version": 1,
    "prompt_sha256": DIGEST,
    "neurons": None,
    "tokens_in": 10,
    "request_sha256": DIGEST,
}
REFUSALS: Final = {
    "a failed call without its error": ({"status": "error"}, "ck_llm_calls_status_error_class"),
    "a successful call with an error": (
        {"error_class": "timeout"},
        "ck_llm_calls_status_error_class",
    ),
    "a prompt without its digest": ({"prompt_sha256": None}, "ck_llm_calls_prompt"),
    "a prompt without its version": ({"prompt_version": None}, "ck_llm_calls_prompt"),
    "neurons for a chat call": ({"neurons": 1.5}, "ck_llm_calls_neurons_operation"),
    "negative tokens": ({"tokens_in": -1}, "ck_llm_calls_tokens_in"),
    "a digest that is not hex": ({"request_sha256": "Z" * 64}, "ck_llm_calls_request_sha256"),
    "an unknown operation": ({"operation": "draw"}, "ck_llm_calls_operation"),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
        pune_employee: An employee of the Pune office.
    """

    database: Database
    ids: Mapping[str, Any]
    pune_employee: Principal


def pune_employee(owner_url: str) -> Principal:
    """Return an active employee (not a manager) of the Pune office."""
    ((user_id, employee_id),) = fetch_all(
        owner_url,
        "SELECT u.id, u.employee_id FROM app.users u "
        "JOIN app.employees e ON e.id = u.employee_id "
        "JOIN app.locations l ON l.id = e.location_id "
        "WHERE l.city = 'Pune' AND u.role = 'employee' AND e.status = 'active' "
        "ORDER BY u.email LIMIT 1",
    )
    return Principal(user_id, employee_id, Role.EMPLOYEE)


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with the calls of `ROWS` added."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    ids = ADDED | {
        "digest": DIGEST,
        "run": uuid.uuid4(),
        "priya_user": people[Persona.PRIYA].user_id,
    }
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        for statement in ROWS:
            conn.execute(statement, ids)
    yield Secured(copy, ids, pune_employee(copy.owner_url))
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "pune_employee": user_context(secured.pune_employee),
        "system": system_context("test"),
    } | personas


async def test_hr_admins_and_the_system_read_every_call_and_nobody_else_any(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(secured.database.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], TABLE) for who in WHO}

    total = len(ADDED)
    assert seen == {
        "nobody": 0,
        "priya": 0,
        "pune_employee": 0,
        "arjun": 0,
        "meera": total,
        "kabir": total,
        "system": total,
    }


@pytest.mark.parametrize("change", list(WRITES))
async def test_only_the_system_writes_the_log_and_nobody_updates_it(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


@pytest.mark.parametrize("refusal", list(REFUSALS))
def test_a_call_that_breaks_a_rule_is_refused(secured: Secured, refusal: str) -> None:
    changes, constraint = REFUSALS[refusal]
    statement = REFUSAL_COLUMNS + VALUES
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation) as refused,
    ):
        conn.execute(statement, {**GOOD, **changes})

    assert refused.value.diag.constraint_name == constraint


def test_the_good_call_the_refusals_start_from_is_accepted(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(REFUSAL_COLUMNS + VALUES, GOOD)
        conn.rollback()


def test_a_call_names_a_real_user(secured: Secured) -> None:
    statement = (
        "INSERT INTO ai.llm_calls (created_at, quota_day, operation, purpose, mode, cassette, "
        "budget_class, tokens_in, tokens_out, latency_ms, retries, status, user_id) VALUES "
        "(now(), '2026-10-26', 'chat', 'answer', 'fake', 'none', 'eval', 1, 1, 1, 0, 'ok', "
        "%(user)s)"
    )
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.ForeignKeyViolation) as refused,
    ):
        conn.execute(statement, {"user": uuid.uuid4()})

    assert refused.value.diag.constraint_name == "fk_llm_calls_user_id_users"
