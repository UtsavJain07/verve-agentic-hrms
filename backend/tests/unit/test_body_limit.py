"""The request body limit: a body over its route's limit is refused before anything reads it.

A JSON-RPC path (the MCP endpoint) is refused with a JSON-RPC error; every other path with a
problem.
"""

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Final

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Request
from starlette.types import Message, Receive, Scope, Send

from verve import main
from verve.core.errors import PROBLEM_MEDIA_TYPE
from verve.core.middleware import (
    CONTENT_SECURITY_POLICY,
    DEFAULT_BODY_LIMIT,
    MIB,
    SECURITY_HEADERS,
    BodyLimitMiddleware,
)
from verve.modules.files.limits import UPLOAD_BODY_LIMIT

LIMIT: Final = 8
UPLOAD_LIMIT: Final = 16
# A route with a limit of its own, as an upload route has.
UPLOAD: Final = ("PUT", "/api/v1/uploads/{upload_id}")
NOTES: Final = "/api/v1/notes"
RPC: Final = "/mcp"
# The refusal a JSON-RPC client reads, at the application's limit of 1 MiB.
RPC_REFUSAL: Final = {
    "jsonrpc": "2.0",
    "id": None,
    "error": {"code": -32600, "message": "The request body is larger than 1 MiB."},
}


@dataclass
class Exchange:
    """One request through the limit: the response, and what the route and the limit read.

    Attributes:
        status: The response status.
        headers: The response headers.
        body: The response body.
        routed: The bodies the route read whole.
        receives: How many messages were taken from the client.
    """

    status: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    routed: list[bytes] = field(default_factory=list)
    receives: int = 0

    def problem(self) -> dict[str, Any]:
        assert self.headers["content-type"] == PROBLEM_MEDIA_TYPE
        problem: dict[str, Any] = json.loads(self.body)
        return problem


async def send_through(
    method: str,
    path: str,
    chunks: Sequence[bytes],
    headers: dict[str, str],
    *,
    default: int = LIMIT,
    complete: bool = True,
    jsonrpc_paths: Sequence[str] = (),
) -> Exchange:
    """Send a body in `chunks` through the limit to a route that reads all of it.

    With `complete` false the client leaves after the last chunk instead of ending the body.
    """
    exchange = Exchange()
    pending: list[Message] = [
        {"type": "http.request", "body": chunk, "more_body": not complete or number < len(chunks)}
        for number, chunk in enumerate(chunks, start=1)
    ]

    async def receive() -> Message:
        exchange.receives += 1
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def route(_scope: Scope, receive: Receive, send: Send) -> None:
        body, more = b"", True
        while more:
            message = await receive()
            body += message.get("body", b"")
            more = message.get("more_body", False)
        exchange.routed.append(body)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            exchange.status = message["status"]
            exchange.headers = {
                name.decode("latin-1"): value.decode("latin-1")
                for name, value in message["headers"]
            }
        else:
            exchange.body += message.get("body", b"")

    scope: Scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [
            (name.encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()
        ],
    }
    limited = BodyLimitMiddleware(
        route, default=default, routes={UPLOAD: UPLOAD_LIMIT}, jsonrpc_paths=jsonrpc_paths
    )
    await limited(scope, receive, send)
    return exchange


async def test_a_declared_size_over_the_limit_is_refused_unread() -> None:
    exchange = await send_through("POST", NOTES, [b"x" * 9], {"content-length": "9"})

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.problem() == {
        "type": "urn:verve:problem:payload-too-large",
        "title": "Payload too large",
        "status": 413,
        "detail": "The request body is larger than the 8 bytes this route accepts.",
        "instance": NOTES,
    }
    assert exchange.routed == []
    assert exchange.receives == 0


async def test_a_declared_size_within_the_limit_reaches_the_route() -> None:
    exchange = await send_through("POST", NOTES, [b"x" * 8], {"content-length": "8"})

    assert exchange.status == HTTPStatus.OK
    assert exchange.routed == [b"x" * 8]


async def test_a_streamed_body_is_refused_as_soon_as_it_passes_the_limit() -> None:
    chunks = [b"x" * 5, b"x" * 5, b"x" * 5]

    exchange = await send_through("POST", NOTES, chunks, {"transfer-encoding": "chunked"})

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.problem()["type"] == "urn:verve:problem:payload-too-large"
    assert exchange.routed == []
    assert exchange.receives == 2


async def test_a_streamed_body_within_the_limit_reaches_the_route_whole() -> None:
    chunks = [b"abc", b"", b"defgh"]

    exchange = await send_through("POST", NOTES, chunks, {"transfer-encoding": "chunked"})

    assert exchange.status == HTTPStatus.OK
    assert exchange.routed == [b"abcdefgh"]


async def test_chunks_decide_the_size_even_beside_a_declared_one() -> None:
    headers = {"content-length": "4", "transfer-encoding": "chunked"}

    exchange = await send_through("POST", NOTES, [b"x" * 5, b"x" * 5], headers)

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.routed == []


@pytest.mark.parametrize("headers", [{}, {"content-length": "nine"}, {"content-length": "²"}])
async def test_a_body_without_a_usable_declared_size_is_counted(headers: dict[str, str]) -> None:
    exchange = await send_through("POST", NOTES, [b"x" * 9], headers)

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.routed == []


async def test_a_request_without_a_body_reaches_the_route() -> None:
    exchange = await send_through("GET", NOTES, [b""], {})

    assert exchange.status == HTTPStatus.OK
    assert exchange.routed == [b""]


async def test_a_client_that_leaves_mid_body_is_left_to_the_route() -> None:
    headers = {"transfer-encoding": "chunked"}

    exchange = await send_through("POST", NOTES, [b"abc"], headers, complete=False)

    # The route reads the chunk, then learns the client left, as it would have without the limit.
    assert exchange.routed == [b"abc"]
    assert exchange.receives == 2


@pytest.mark.parametrize(
    ("method", "path", "size", "status"),
    [
        ("PUT", "/api/v1/uploads/7", UPLOAD_LIMIT, HTTPStatus.OK),
        ("PUT", "/api/v1/uploads/7", UPLOAD_LIMIT + 1, HTTPStatus.CONTENT_TOO_LARGE),
        ("POST", "/api/v1/uploads/7", LIMIT + 1, HTTPStatus.CONTENT_TOO_LARGE),
        ("PUT", "/api/v1/uploads/7/notes", LIMIT + 1, HTTPStatus.CONTENT_TOO_LARGE),
        ("PUT", "/api/v1/uploads", LIMIT + 1, HTTPStatus.CONTENT_TOO_LARGE),
    ],
)
async def test_a_limit_of_its_own_holds_for_its_method_and_path_only(
    method: str, path: str, size: int, status: HTTPStatus
) -> None:
    exchange = await send_through(method, path, [b"x" * size], {"content-length": str(size)})

    assert exchange.status == status


async def test_the_refusal_names_the_routes_limit() -> None:
    upload = await send_through("PUT", "/api/v1/uploads/7", [b""], {"content-length": "17"})
    note = await send_through("POST", NOTES, [b""], {"content-length": str(MIB + 1)}, default=MIB)

    assert upload.problem()["detail"] == (
        "The request body is larger than the 16 bytes this route accepts."
    )
    assert note.problem()["detail"] == (
        "The request body is larger than the 1 MiB this route accepts."
    )


async def test_a_declared_size_over_the_limit_on_a_json_rpc_path_is_a_json_rpc_error() -> None:
    exchange = await send_through(
        "POST", RPC, [b""], {"content-length": str(MIB + 1)}, default=MIB, jsonrpc_paths=[RPC]
    )

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.headers["content-type"] == "application/json"
    assert json.loads(exchange.body) == RPC_REFUSAL
    assert exchange.routed == []
    assert exchange.receives == 0


async def test_a_streamed_body_over_the_limit_on_a_json_rpc_path_is_a_json_rpc_error() -> None:
    chunks = [b"x" * MIB, b"x", b"x"]

    exchange = await send_through(
        "POST", RPC, chunks, {"transfer-encoding": "chunked"}, default=MIB, jsonrpc_paths=[RPC]
    )

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.headers["content-type"] == "application/json"
    assert json.loads(exchange.body) == RPC_REFUSAL
    assert exchange.routed == []
    assert exchange.receives == 2


@pytest.mark.parametrize("headers", [{"content-length": "9"}, {"transfer-encoding": "chunked"}])
async def test_other_paths_keep_the_problem_beside_a_json_rpc_path(
    headers: dict[str, str],
) -> None:
    exchange = await send_through("POST", NOTES, [b"x" * 9], headers, jsonrpc_paths=[RPC])

    assert exchange.status == HTTPStatus.CONTENT_TOO_LARGE
    assert exchange.problem()["type"] == "urn:verve:problem:payload-too-large"
    assert exchange.routed == []


async def test_a_json_rpc_body_within_the_limit_reaches_the_route() -> None:
    exchange = await send_through(
        "POST", RPC, [b"x" * 8], {"content-length": "8"}, jsonrpc_paths=[RPC]
    )

    assert exchange.status == HTTPStatus.OK
    assert exchange.routed == [b"x" * 8]


async def test_other_connection_types_pass_through() -> None:
    seen: list[str] = []

    async def inner(scope: Scope, _receive: Receive, _send: Send) -> None:
        seen.append(scope["type"])

    async def nothing() -> Message:
        return {"type": "lifespan.startup"}

    async def discard(_message: Message) -> None:
        return None

    await BodyLimitMiddleware(inner, default=LIMIT, routes={})(
        {"type": "lifespan"}, nothing, discard
    )

    assert seen == ["lifespan"]


@pytest.fixture
def notes(app: FastAPI) -> list[int]:
    """The sizes of the bodies a test route of the API read."""
    sizes: list[int] = []

    @app.post("/notes")
    async def take_note(request: Request) -> None:
        sizes.append(len(await request.body()))

    return sizes


async def test_the_api_takes_a_body_of_one_mebibyte(
    client: httpx.AsyncClient, notes: list[int]
) -> None:
    response = await client.post("/notes", content=b"x" * MIB)

    assert response.status_code == HTTPStatus.OK
    assert notes == [MIB]


async def test_the_api_refuses_a_larger_body_with_a_problem_and_its_headers(
    client: httpx.AsyncClient, notes: list[int]
) -> None:
    response = await client.post(
        "/notes", content=b"x" * (MIB + 1), headers={"X-Request-ID": "req-12345678"}
    )

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json() == {
        "type": "urn:verve:problem:payload-too-large",
        "title": "Payload too large",
        "status": 413,
        "detail": "The request body is larger than the 1 MiB this route accepts.",
        "instance": "/notes",
        "request_id": "req-12345678",
    }
    assert response.headers["x-request-id"] == "req-12345678"
    for name, value in SECURITY_HEADERS:
        assert response.headers[name] == value
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert notes == []


async def test_the_api_refuses_a_larger_streamed_body(
    client: httpx.AsyncClient, notes: list[int]
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"x" * MIB
        yield b"x"

    response = await client.post("/notes", content=chunks())

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE
    assert response.json()["type"] == "urn:verve:problem:payload-too-large"
    assert notes == []


async def test_the_api_refuses_a_larger_body_on_the_mcp_endpoint_as_json_rpc(
    client: httpx.AsyncClient,
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"x" * MIB
        yield b"x"

    declared = await client.post(RPC, content=b"x" * (MIB + 1))
    streamed = await client.post(RPC, content=chunks())

    for response in (declared, streamed):
        assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE
        assert response.headers["content-type"] == "application/json"
        assert response.json() == RPC_REFUSAL


def test_the_upload_routes_take_six_mebibytes_and_every_other_route_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    router = APIRouter(prefix="/recruiting")

    @router.put("/applications/{application_id}/resume")
    async def upload_resume(application_id: str) -> str:
        return application_id

    @router.post("/applications")
    async def add_application() -> None:
        return None

    @router.post("/notes")
    async def take_note() -> None:
        return None

    monkeypatch.setattr(main, "API_ROUTERS", (router,))

    assert main.upload_limits() == {
        ("PUT", "/api/v1/recruiting/applications/{application_id}/resume"): 6 * MIB,
        ("POST", "/api/v1/recruiting/applications"): 6 * MIB,
    }
    assert (UPLOAD_BODY_LIMIT, DEFAULT_BODY_LIMIT) == (6 * MIB, MIB)


def test_the_policy_upload_routes_take_six_mebibytes_once_they_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    router = APIRouter(prefix="/knowledge")

    @router.post("/documents")
    async def create_document() -> None:
        return None

    @router.post("/documents/{document_id}/versions")
    async def upload_document_version(document_id: str) -> str:
        return document_id

    @router.post("/ask")
    async def ask_policies() -> None:
        return None

    monkeypatch.setattr(main, "API_ROUTERS", (router,))

    assert main.upload_limits() == {
        ("POST", "/api/v1/knowledge/documents"): 6 * MIB,
        ("POST", "/api/v1/knowledge/documents/{document_id}/versions"): 6 * MIB,
    }
