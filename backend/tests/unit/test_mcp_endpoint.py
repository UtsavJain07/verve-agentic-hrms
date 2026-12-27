"""The MCP endpoint's outer rules, before any JSON-RPC method runs.

The endpoint refuses GET and DELETE, serves the protected resource metadata, goes quiet when the
server is turned off, and stays out of the OpenAPI schema. An address that has used up its failed
verifications is refused before its token is looked at; a body too deeply nested to read is
refused like any other unreadable body; an unexpected failure is still answered in JSON-RPC; and
the request's log line keeps a tool's name only when it is a plain name.
"""

from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker
from verve.core.config import AppProfile
from verve.main import create_app
from verve.mcp import transport
from verve.mcp.protocol import INTERNAL_ERROR, INVALID_REQUEST, RATE_LIMITED
from verve.mcp.transport import UNAUTHENTICATED_LIMIT

METADATA_PATHS: Final = (
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-protected-resource",
)
MCP: Final = "/mcp"
# The address the application answers MCP clients on, as its default settings allow it.
HOST: Final = {"Host": "localhost:8000"}
PING: Final = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_the_mcp_endpoint_refuses_a_stream_and_a_session_end(
    client: httpx.AsyncClient, method: str
) -> None:
    response = await client.request(method, "/mcp")

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["jsonrpc"] == "2.0"
    assert response.json()["id"] is None
    assert response.json()["error"]["code"] == -32600


@pytest.mark.parametrize("path", METADATA_PATHS)
async def test_the_protected_resource_metadata_names_the_endpoint_and_its_scopes(
    client: httpx.AsyncClient, path: str
) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.json() == {
        "resource": "http://localhost:8000/mcp",
        "bearer_methods_supported": ["header"],
        "scopes_supported": [
            "hr.read",
            "hr.write",
            "pay.read.self",
            "knowledge.read",
            "recruiting.read",
            "analytics.read",
        ],
        "resource_name": "Verve",
        "resource_documentation": "http://localhost:3000/app/settings/ai-connections",
    }


async def test_a_server_turned_off_answers_404_on_the_endpoint_and_its_metadata(
    make_settings: SettingsMaker, run_app: AppRunner
) -> None:
    app = create_app(make_settings(app_profile=AppProfile.DEV, mcp_enabled=False))

    async with run_app(app) as client:
        endpoint = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "x"})
        metadata = [await client.get(path) for path in METADATA_PATHS]

    assert endpoint.status_code == 404
    assert endpoint.json()["id"] is None
    assert [response.status_code for response in metadata] == [404, 404]


def test_the_mcp_routes_stay_out_of_the_schema(app: FastAPI) -> None:
    paths = set(app.openapi()["paths"])

    assert "/mcp" not in paths
    assert not any(path.startswith("/.well-known") for path in paths)
    assert {"/api/v1/me/tokens", "/api/v1/me/mcp", "/api/v1/admin/guardrail-events"} <= paths


async def test_an_address_out_of_failed_verifications_is_refused_before_its_token_is_checked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[str | None] = []

    async def no_such_token(_sessions: Any, authorization: str | None, **_: Any) -> None:
        checked.append(authorization)

    monkeypatch.setattr(transport, "authenticate", no_such_token)
    failed = [
        await client.post(MCP, json=PING, headers=HOST | {"Authorization": f"Bearer wrong-{n}"})
        for n in range(UNAUTHENTICATED_LIMIT)
    ]

    refused = await client.post(
        MCP, json=PING, headers=HOST | {"Authorization": "Bearer one-more-guess"}
    )

    assert [response.status_code for response in failed] == [401] * UNAUTHENTICATED_LIMIT
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == RATE_LIMITED
    assert int(refused.headers["retry-after"]) >= 1
    assert len(checked) == UNAUTHENTICATED_LIMIT
    assert "Bearer one-more-guess" not in checked


async def test_a_body_nested_too_deeply_to_read_is_refused_like_any_unreadable_body(
    client: httpx.AsyncClient,
) -> None:
    nested = b"[" * 100_000 + b"]" * 100_000

    response = await client.post(MCP, content=nested, headers=HOST)

    # Unreadable, the body names no request; without a token the answer is the challenge.
    assert transport.request_id_of(nested) is None
    assert response.status_code == 401
    assert response.json()["jsonrpc"] == "2.0"
    assert response.json()["error"]["code"] == INVALID_REQUEST


async def test_an_unexpected_failure_while_a_request_is_admitted_is_a_json_rpc_internal_error(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, logs: LogCapture
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(transport, "authenticate", broken)

    response = await client.post(MCP, json=PING, headers=HOST | {"Authorization": "Bearer any"})

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert set(body) == {"jsonrpc", "id", "error"}
    assert body["jsonrpc"] == "2.0"
    assert body["id"] is None
    assert body["error"]["code"] == INTERNAL_ERROR
    assert logs.events("mcp_request_failed")


@pytest.mark.parametrize(
    ("name", "logged"),
    [
        ("request_leave", "request_leave"),
        ("x" * 500, None),
        ("request leave", None),
        ("request_leave\nstatus=ok", None),
    ],
)
async def test_the_request_log_keeps_a_tool_name_only_when_it_is_a_plain_name(
    client: httpx.AsyncClient, logs: LogCapture, name: str, logged: str | None
) -> None:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": {}},
    }

    response = await client.post(MCP, json=body, headers=HOST)

    assert response.status_code == 401
    (line,) = logs.events("mcp.request")
    assert line["method"] == "tools/call"
    assert line["target"] == logged
