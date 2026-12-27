"""Helpers for tests of the MCP server: tokens made at run time, clients, answers and raw requests.

Tokens are created through `POST /api/v1/me/tokens` while a test runs and never written down.
`client` is Verve's own MCP client on the in-process application; `approve`, `reject`, `decline`
and `cancel` are the answers a person gives a confirmation form. `message` and `headers` build a
modern request by hand, for the transport's refusals. `write_digests` fingerprints the tables a
change over MCP could touch, so a test can say that nothing was written.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit.databases import fetch_all
from verve.mcp.client import Answer, McpClient, header_value, request_meta
from verve.mcp.protocol import (
    HEADER_METHOD,
    HEADER_NAME,
    HEADER_PROTOCOL_VERSION,
    MODERN,
    CallToolResult,
    ElicitAction,
    ElicitRequest,
    ElicitResult,
    InputRequiredResult,
    Method,
)

TOKENS: Final = "/api/v1/me/tokens"
MCP: Final = "/mcp"
# The address the application answers MCP clients on, as its default settings allow it.
HOST: Final = "localhost:8000"
# The tables a change over MCP writes: none may move when a change is refused.
WRITE_TABLES: Final = (
    "ai.mcp_actions",
    "app.leave_requests",
    "app.regularisations",
    "app.approvals",
    "app.leave_ledger",
)
READ_WRITE: Final = ("hr.read", "hr.write")
PROBLEM_PREFIX: Final = "urn:verve:problem:"


async def create_token(
    api: httpx.AsyncClient,
    headers: Mapping[str, str],
    *,
    name: str = "VS Code",
    scopes: Sequence[str] = ("hr.read",),
    days: int = 30,
) -> tuple[str, dict[str, Any]]:
    """Create a personal access token for the signed-in person.

    Returns:
        The token's text and its record.
    """
    body = {"name": name, "scopes": list(scopes), "expires_in_days": days}
    response = await api.post(TOKENS, json=body, headers=dict(headers))
    assert response.status_code == 201, response.text
    created = response.json()
    token: str = created["token"]
    record: dict[str, Any] = created["access_token"]
    return token, record


def client(app: FastAPI, token: str, *, elicitation: bool = True) -> McpClient:
    """Return Verve's MCP client on the in-process application, bound to `token`."""
    return McpClient(app, token, elicitation=elicitation)


def _answer(action: ElicitAction, content: dict[str, Any] | None = None) -> Answer:
    def answer(_: ElicitRequest) -> ElicitResult:
        return ElicitResult(action=action, content=content)

    return answer


def approve(note: str | None = None) -> Answer:
    """The person accepts the form and approves (with a note, when given)."""
    content: dict[str, Any] = {"decision": "approve"} | ({"note": note} if note else {})
    return _answer(ElicitAction.ACCEPT, content)


def reject(note: str | None = None) -> Answer:
    """The person accepts the form and rejects."""
    content: dict[str, Any] = {"decision": "reject"} | ({"note": note} if note else {})
    return _answer(ElicitAction.ACCEPT, content)


def decline() -> Answer:
    """The person declines the form."""
    return _answer(ElicitAction.DECLINE)


def cancel() -> Answer:
    """The person dismisses the form."""
    return _answer(ElicitAction.CANCEL)


def complete(result: CallToolResult | InputRequiredResult) -> CallToolResult:
    """Return a call's final result, failing the test if it still asks for input."""
    assert isinstance(result, CallToolResult), result
    return result


def asked(result: CallToolResult | InputRequiredResult) -> InputRequiredResult:
    """Return a call's input-required result, failing the test if it completed."""
    assert isinstance(result, InputRequiredResult), result
    return result


def text_of(result: CallToolResult) -> str:
    """Return the text of a result's content blocks, joined."""
    return "\n".join(block.text for block in result.content if block.type == "text")


def message(
    method: str,
    params: Mapping[str, Any] | None = None,
    *,
    elicitation: bool = False,
    request_id: int | str = 1,
    meta: bool = True,
) -> dict[str, Any]:
    """Return a JSON-RPC request with a modern `_meta` (unless `meta` is false)."""
    body = dict(params or {})
    if meta:
        body["_meta"] = request_meta(elicitation=elicitation)
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": body}


def headers(
    token: str | None,
    method: str,
    *,
    name: str | None = None,
    version: str = MODERN,
    **extra: str,
) -> dict[str, str]:
    """Return the headers of a modern request: host, token, revision, method and name."""
    sent = {
        "Host": HOST,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        HEADER_PROTOCOL_VERSION: version,
        HEADER_METHOD: method,
    }
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    if name is not None:
        sent[HEADER_NAME] = header_value(name)
    return sent | extra


async def post(
    api: httpx.AsyncClient,
    token: str | None,
    method: str,
    params: Mapping[str, Any] | None = None,
    *,
    elicitation: bool = False,
    **extra: str,
) -> httpx.Response:
    """Send one modern request through a plain HTTP client, its headers mirroring the body."""
    body = message(method, params, elicitation=elicitation)
    named = (params or {}).get("uri" if method == Method.RESOURCES_READ else "name")
    sent = headers(token, method, name=named if isinstance(named, str) else None, **extra)
    return await api.post(MCP, json=body, headers=sent)


def write_digests(owner_url: str, tables: Iterable[str] = WRITE_TABLES) -> dict[str, Any]:
    """Return each table's row count and a digest of its rows, read as the schema owner."""
    digests: dict[str, Any] = {}
    for table in tables:
        ((count, digest),) = fetch_all(
            owner_url,
            f"SELECT count(*), md5(coalesce(string_agg(t::text, ',' ORDER BY t::text), '')) "  # noqa: S608
            f"FROM {table} t",
        )
        digests[table] = (count, digest)
    return digests


def slug_of(response: httpx.Response) -> str:
    """Return the slug of a problem response: `token-limit` from `urn:verve:problem:token-limit`."""
    return str(response.json()["type"]).removeprefix(PROBLEM_PREFIX)


def count(owner_url: str, query: str, *params: Any) -> int:
    """Return the single number a query counts, read as the schema owner."""
    ((found,),) = fetch_all(owner_url, query, params)
    number: int = found
    return number
