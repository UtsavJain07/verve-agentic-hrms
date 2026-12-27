"""The transport's conformance: one JSON-RPC message per POST, its headers checked against it.

A Host the server does not answer for is 421, an Origin not allowed 403; `GET` and `DELETE` are
405; a body over 1 MiB is 413; a batch is -32600 and bad JSON (or JSON nested too deeply to
read) -32700; an unknown method is HTTP
404 with -32601; a notification gets 202 and no body. A modern request's revision, method and
name headers must mirror its body (-32020), and its revision must be one the server speaks
(-32022). Legacy clients are answered statelessly. Responses are `application/json`.
"""

import base64
import json
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from testkit.mcp import MCP, READ_WRITE, create_token, headers, message, post
from verve.mcp.protocol import (
    HEADER_MISMATCH,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LEGACY,
    METHOD_NOT_FOUND,
    MODERN,
    PARSE_ERROR,
    UNSUPPORTED_PROTOCOL_VERSION,
)
from verve.mcp.server import INSTRUCTIONS
from verve.modules.identity.schemas import Persona

DISCOVER: Final = "server/discover"
PROMPT: Final = "summarise_team_attendance"

type As = Callable[[Persona], dict[str, str]]


@pytest.fixture
async def token(api: httpx.AsyncClient, as_: As) -> str:
    """A token of Arjun's that reads and writes."""
    made, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)
    return made


def error_of(response: httpx.Response) -> dict[str, Any]:
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["jsonrpc"] == "2.0"
    error: dict[str, Any] = body["error"]
    return error


async def test_a_host_the_server_does_not_answer_for_is_421(
    api: httpx.AsyncClient, token: str
) -> None:
    response = await post(api, token, DISCOVER, Host="verve.example.com")

    assert response.status_code == 421
    assert error_of(response)["code"] == INVALID_REQUEST


@pytest.mark.parametrize("origin", ["https://evil.example.com", "http://localhost:8000", "null"])
async def test_any_origin_not_allowed_is_403(
    api: httpx.AsyncClient, token: str, origin: str
) -> None:
    response = await post(api, token, DISCOVER, Origin=origin)

    assert response.status_code == 403
    assert error_of(response)["code"] == INVALID_REQUEST


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_a_stream_or_a_session_end_is_405(api: httpx.AsyncClient, method: str) -> None:
    response = await api.request(method, MCP, headers=headers(None, DISCOVER))

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert error_of(response)["code"] == INVALID_REQUEST


async def test_a_body_over_one_mib_is_413(api: httpx.AsyncClient, token: str) -> None:
    padding = "x" * (1024 * 1024)
    body = json.dumps(message("ping", {"padding": padding})).encode()

    response = await api.post(MCP, content=body, headers=headers(token, "ping"))

    assert response.status_code == 413


async def test_a_batch_is_invalid(api: httpx.AsyncClient, token: str) -> None:
    batch = json.dumps([message(DISCOVER), message(DISCOVER, request_id=2)]).encode()

    response = await api.post(MCP, content=batch, headers=headers(token, DISCOVER))

    assert response.status_code == 400
    assert error_of(response)["code"] == INVALID_REQUEST


@pytest.mark.parametrize("body", [b"{not json", b"", b"\xff\xfe"])
async def test_a_body_that_is_not_json_is_a_parse_error(
    api: httpx.AsyncClient, token: str, body: bytes
) -> None:
    response = await api.post(MCP, content=body, headers=headers(token, DISCOVER))

    assert response.status_code == 400
    error = error_of(response)
    assert error["code"] == PARSE_ERROR
    assert response.json()["id"] is None


async def test_a_body_nested_too_deeply_to_read_is_a_parse_error(
    api: httpx.AsyncClient, token: str
) -> None:
    nested = b"[" * 100_000 + b"]" * 100_000

    response = await api.post(MCP, content=nested, headers=headers(token, DISCOVER))

    assert response.status_code == 400
    assert error_of(response)["code"] == PARSE_ERROR
    assert response.json()["id"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"jsonrpc": "1.0", "id": 1, "method": DISCOVER},
        {"jsonrpc": "2.0", "id": None, "method": DISCOVER},
        {"jsonrpc": "2.0", "id": True, "method": DISCOVER},
        {"jsonrpc": "2.0", "id": 1},
        "just a string",
    ],
)
async def test_anything_but_one_request_is_invalid(
    api: httpx.AsyncClient, token: str, body: Any
) -> None:
    response = await api.post(MCP, json=body, headers=headers(token, DISCOVER))

    assert response.status_code == 400
    assert error_of(response)["code"] == INVALID_REQUEST


@pytest.mark.parametrize("method", ["sampling/createMessage", "tasks/list", "initialized", "x"])
async def test_an_unknown_method_is_404(api: httpx.AsyncClient, token: str, method: str) -> None:
    response = await post(api, token, method)

    assert response.status_code == 404
    assert error_of(response)["code"] == METHOD_NOT_FOUND
    assert response.json()["id"] == 1


async def test_a_notification_gets_202_and_no_body(api: httpx.AsyncClient, token: str) -> None:
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}

    response = await api.post(
        MCP, json=notification, headers=headers(token, "notifications/initialized")
    )

    assert response.status_code == 202
    assert response.content == b""


@pytest.mark.parametrize(
    ("header", "value"),
    [
        ("MCP-Protocol-Version", None),
        ("MCP-Protocol-Version", LEGACY[0]),
        ("Mcp-Method", None),
        ("Mcp-Method", "tools/list"),
        ("Mcp-Name", None),
        ("Mcp-Name", "explain_my_payslip"),
        ("Mcp-Name", "=?base64?not base64?="),
    ],
)
async def test_a_header_missing_or_disagreeing_with_the_body_is_refused(
    api: httpx.AsyncClient, token: str, header: str, value: str | None
) -> None:
    sent = headers(token, "prompts/get", name=PROMPT)
    if value is None:
        del sent[header]
    else:
        sent[header] = value
    body = message("prompts/get", {"name": PROMPT, "arguments": {}})

    response = await api.post(MCP, json=body, headers=sent)

    assert response.status_code == 400
    error = error_of(response)
    assert error["code"] == HEADER_MISMATCH
    assert header in error["message"]


async def test_a_name_header_may_be_sent_base64_encoded(api: httpx.AsyncClient, token: str) -> None:
    encoded = base64.b64encode(PROMPT.encode()).decode()
    sent = headers(token, "prompts/get") | {"Mcp-Name": f"=?base64?{encoded}?="}
    body = message("prompts/get", {"name": PROMPT, "arguments": {}})

    response = await api.post(MCP, json=body, headers=sent)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["messages"]


@pytest.mark.parametrize("version", ["2024-11-05", "2099-01-01", "latest"])
async def test_a_revision_the_server_does_not_speak_is_refused(
    api: httpx.AsyncClient, token: str, version: str
) -> None:
    body = message(DISCOVER)
    body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] = version

    response = await api.post(MCP, json=body, headers=headers(token, DISCOVER, version=version))

    assert response.status_code == 400
    error = error_of(response)
    assert error["code"] == UNSUPPORTED_PROTOCOL_VERSION
    assert error["data"] == {"supported": [MODERN, *LEGACY], "requested": version}


async def test_a_modern_request_without_its_meta_is_invalid(
    api: httpx.AsyncClient, token: str
) -> None:
    response = await api.post(
        MCP, json=message(DISCOVER, meta=False), headers=headers(token, DISCOVER)
    )

    assert response.status_code == 400
    assert error_of(response)["code"] == INVALID_PARAMS


async def test_session_and_stream_headers_are_ignored(api: httpx.AsyncClient, token: str) -> None:
    sent = headers(token, DISCOVER) | {"Mcp-Session-Id": "abc123", "Last-Event-ID": "7"}
    response = await api.post(MCP, json=message(DISCOVER), headers=sent)

    assert response.status_code == 200, response.text
    assert "mcp-session-id" not in response.headers


async def test_discovery_names_the_revisions_capabilities_server_and_instructions(
    api: httpx.AsyncClient, token: str
) -> None:
    response = await post(api, token, DISCOVER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    result = response.json()["result"]
    assert result["resultType"] == "complete"
    assert result["supportedVersions"] == [MODERN, *LEGACY]
    assert result["capabilities"] == {
        "tools": {"listChanged": False},
        "resources": {"subscribe": False, "listChanged": False},
        "prompts": {"listChanged": False},
    }
    assert result["instructions"] == INSTRUCTIONS
    assert result["ttlMs"] == 3_600_000
    assert result["cacheScope"] == "private"
    server = result["_meta"]["io.modelcontextprotocol/serverInfo"]
    assert (server["name"], server["title"]) == ("verve", "Verve")
    assert server["version"]


@pytest.mark.parametrize("version", LEGACY)
async def test_a_legacy_client_is_answered_without_a_session(
    api: httpx.AsyncClient, token: str, version: str
) -> None:
    opening = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {"elicitation": {}},
            "clientInfo": {"name": "older-editor", "version": "1.0"},
        },
    }
    sent = {"Host": "localhost:8000", "Authorization": f"Bearer {token}"}

    opened = await api.post(MCP, json=opening, headers=sent)
    pinged = await api.post(MCP, json={"jsonrpc": "2.0", "id": 2, "method": "ping"}, headers=sent)
    listed = await api.post(
        MCP,
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        headers=sent | {"MCP-Protocol-Version": version},
    )

    assert opened.status_code == 200, opened.text
    result = opened.json()["result"]
    assert result["protocolVersion"] == version
    assert result["serverInfo"]["name"] == "verve"
    assert "mcp-session-id" not in opened.headers
    assert pinged.status_code == 200
    assert pinged.json()["result"] == {"resultType": "complete"}
    assert listed.status_code == 200
    # Arjun's 20 reads and 4 writes, and `get_action_status`.
    assert len(listed.json()["result"]["tools"]) == 25


async def test_an_unknown_legacy_revision_settles_on_the_latest(
    api: httpx.AsyncClient, token: str
) -> None:
    opening = {
        "jsonrpc": "2.0",
        "id": "open",
        "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
    }

    response = await api.post(
        MCP, json=opening, headers={"Host": "localhost:8000", "Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == "open"
    assert response.json()["result"]["protocolVersion"] == LEGACY[0]


async def test_a_string_id_comes_back_as_sent(api: httpx.AsyncClient, token: str) -> None:
    response = await api.post(
        MCP, json=message(DISCOVER, request_id="abc-1"), headers=headers(token, DISCOVER)
    )

    assert response.status_code == 200
    assert response.json()["id"] == "abc-1"
