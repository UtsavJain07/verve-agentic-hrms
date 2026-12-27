"""Row-level security and column grants of access tokens, MCP calls and MCP actions.

Priya creates a token through the API and proposes a change from a client without a form, so a
token, a call and an action exist. Then raw SQL as the app role, for nobody, Priya, a Pune
employee, Arjun (their manager), Meera (HR), Kabir (admin) and the system in turn, on one pooled
connection: a token is seen and changed by its owner and the system only, and only in its use and
revocation columns; a call is its owner's and the system's, and never changes; an action is seen
by its owner, admins and the system, changed by its owner and the system in its decision columns
only; only the system deletes any of them.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.mcp import READ_WRITE, client, complete, create_token
from testkit.rls import CHANGED, REFUSED, UNCHANGED, persona_principals, user_context
from testkit.talent import attempt, one_connection, visible_rows
from testkit.tools import pune_employee
from verve.core.context import RequestContext, system_context
from verve.modules.identity.schemas import Persona

WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,
    "arjun": Persona.ARJUN,
    "meera": Persona.MEERA,
    "kabir": Persona.KABIR,
}
TABLES: Final = ("app.personal_access_tokens", "ai.mcp_calls", "ai.mcp_actions")
# Priya has two tokens: one used for a call, and a spare that nothing refers to yet.
SEEN: Final = {
    "app.personal_access_tokens": "0200002",
    "ai.mcp_calls": "0100001",
    "ai.mcp_actions": "0100011",
}

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    "use a token": (
        "UPDATE app.personal_access_tokens SET last_used_at = now() WHERE id = :token",
        "NRNNNNR",
    ),
    "revoke a token": (
        "UPDATE app.personal_access_tokens "
        "SET revoked_at = now(), revoked_reason = 'user', version = version + 1 WHERE id = :token",
        "NRNNNNR",
    ),
    "rename a token": (
        "UPDATE app.personal_access_tokens SET name = 'Renamed' WHERE id = :token",
        "D" * 7,
    ),
    "widen a token's scopes": (
        "UPDATE app.personal_access_tokens SET scopes = ARRAY['hr.read', 'hr.write'] "
        "WHERE id = :token",
        "D" * 7,
    ),
    "change a token's hash": (
        "UPDATE app.personal_access_tokens SET token_hash = sha256(token_hash) WHERE id = :token",
        "D" * 7,
    ),
    "extend a token": (
        "UPDATE app.personal_access_tokens SET expires_at = expires_at + interval '1 day' "
        "WHERE id = :token",
        "D" * 7,
    ),
    "hand a token to someone else": (
        "UPDATE app.personal_access_tokens SET user_id = user_id WHERE id = :token",
        "D" * 7,
    ),
    "copy a token": (
        "INSERT INTO app.personal_access_tokens "
        "(id, user_id, name, prefix, token_hash, scopes, expires_at, created_at, updated_at, "
        "version) SELECT gen_random_uuid(), user_id, name || ' copy', prefix, "
        "sha256(token_hash), scopes, expires_at, created_at, updated_at, 1 "
        "FROM app.personal_access_tokens WHERE id = :token",
        "NRNNNND",
    ),
    # Only a token nothing refers to can go: calls and changes keep theirs.
    "delete a token": ("DELETE FROM app.personal_access_tokens WHERE id = :spare", "NNNNNNR"),
    "change a call": ("UPDATE ai.mcp_calls SET status = 'ok' WHERE id = :call", "D" * 7),
    "copy a call": (
        "INSERT INTO ai.mcp_calls "
        "(id, at, token_id, user_id, request_id, method, target, status, latency_ms, "
        "protocol_version) SELECT gen_random_uuid(), at, token_id, user_id, request_id, method, "
        "target, status, latency_ms, protocol_version FROM ai.mcp_calls WHERE id = :call",
        "NRNNNNR",
    ),
    "delete a call": ("DELETE FROM ai.mcp_calls WHERE id = :call", "NNNNNNR"),
    "touch an action": (
        "UPDATE ai.mcp_actions SET version = version + 1 WHERE id = :action",
        "NRNNNNR",
    ),
    "reject an action": (
        "UPDATE ai.mcp_actions SET status = 'rejected', decided_via = 'inbox', "
        "decided_at = now() WHERE id = :action",
        "NRNNNNR",
    ),
    "change an action's tool": (
        "UPDATE ai.mcp_actions SET tool = 'cancel_leave_request' WHERE id = :action",
        "D" * 7,
    ),
    "change an action's arguments": (
        "UPDATE ai.mcp_actions SET args = '{}'::jsonb WHERE id = :action",
        "D" * 7,
    ),
    "change an action's token": (
        "UPDATE ai.mcp_actions SET token_id = token_id WHERE id = :action",
        "D" * 7,
    ),
    "change an action's deadline": (
        "UPDATE ai.mcp_actions SET expires_at = expires_at WHERE id = :action",
        "D" * 7,
    ),
    "copy an action": (
        "INSERT INTO ai.mcp_actions "
        "(id, token_id, user_id, employee_id, call_id, tool, args, args_sha256, preview, "
        "preview_sha256, risk, summary, status, asked_via, expires_at, action_ref, created_at, "
        "updated_at, version) SELECT gen_random_uuid(), token_id, user_id, employee_id, "
        "gen_random_uuid(), tool, args, args_sha256, preview, preview_sha256, risk, summary, "
        "'proposed', 'elicitation', expires_at, token_id::text || ':' || gen_random_uuid()::text, "
        "created_at, updated_at, 1 FROM ai.mcp_actions WHERE id = :action",
        "NRNNNDR",
    ),
    "delete an action": ("DELETE FROM ai.mcp_actions WHERE id = :action", "NNNNNNR"),
}

type As = Callable[[Persona], dict[str, str]]


@dataclass(frozen=True, slots=True)
class Seeded:
    """Priya's tokens, call and action, and who acts.

    Attributes:
        ids: The token, the spare token, the call and the action.
        contexts: Each actor's request context (`None` for nobody).
    """

    ids: Mapping[str, uuid.UUID]
    contexts: Mapping[str, RequestContext | None]


@pytest.fixture
async def seeded(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> Seeded:
    """Priya's token, one call with it and the change it proposed, made through the app; and a
    spare token of theirs."""
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    _, spare = await create_token(api, as_(Persona.PRIYA), name="Spare")
    casual = {
        "leave_type": "CL",
        "start_date": "2026-10-29",
        "end_date": "2026-10-30",
        "reason": "Family function",
    }
    async with client(company_app, token, elicitation=False) as mcp:
        report = complete(await mcp.call_tool("request_leave", casual)).structured_content
    ((call_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM ai.mcp_calls WHERE token_id = %s",
        (uuid.UUID(record["id"]),),
    )
    people = persona_principals(company.owner_url)
    actors = {who: people[persona] for who, persona in PERSONAS.items()}
    actors["pune_employee"] = pune_employee(company.owner_url)
    contexts: dict[str, RequestContext | None] = {
        who: user_context(principal) for who, principal in actors.items()
    }
    return Seeded(
        ids={
            "token": uuid.UUID(record["id"]),
            "spare": uuid.UUID(spare["id"]),
            "call": call_id,
            "action": uuid.UUID(report["action_id"]),
        },
        contexts=contexts | {"nobody": None, "system": system_context("test")},
    )


async def test_each_row_is_seen_by_its_owner_admins_where_allowed_and_the_system(
    company: Database, seeded: Seeded
) -> None:
    async with one_connection(company.app_url) as sessions:
        seen: dict[str, str] = {}
        for table in TABLES:
            counts = [await visible_rows(sessions, seeded.contexts[who], table) for who in WHO]
            seen[table] = "".join(str(count) for count in counts)

    assert seen == SEEN


@pytest.mark.parametrize("change", list(WRITES))
async def test_only_the_owner_and_the_system_change_rows_and_only_their_granted_columns(
    company: Database, seeded: Seeded, change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(company.app_url) as sessions:
        outcomes = [
            await attempt(sessions, seeded.contexts[who], statement, seeded.ids) for who in WHO
        ]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}
