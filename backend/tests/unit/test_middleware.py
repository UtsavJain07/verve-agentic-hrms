"""Request ids, access logs and security headers."""

import re
import secrets
from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from testkit import AppRunner, LogCapture, SettingsMaker
from verve.core.config import AppProfile
from verve.core.middleware import (
    CONTENT_SECURITY_POLICY,
    SECURITY_HEADERS,
    STRICT_TRANSPORT_SECURITY,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    accepted_request_id,
)
from verve.main import create_app

GENERATED_ID = re.compile(r"[0-9a-f]{32}")


def demo_database_url() -> str:
    # Nothing listens on port 1: the startup role check gives up at once.
    return f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve"


async def no_message() -> Message:
    return {"type": "http.disconnect"}


async def discard(_message: Message) -> None:
    return None


@pytest.mark.parametrize("request_id", ["abcdefgh", "req-12345678", "a.b_c-d" * 9, "A" * 64])
def test_well_formed_request_ids_are_accepted(request_id: str) -> None:
    assert accepted_request_id(request_id) == request_id


@pytest.mark.parametrize("request_id", [None, "", "short", "has spaces in it", "A" * 65, "x/y" * 4])
def test_other_request_ids_are_refused(request_id: str | None) -> None:
    assert accepted_request_id(request_id) is None


async def test_the_callers_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "req-12345678"})

    assert response.headers["x-request-id"] == "req-12345678"


@pytest.mark.parametrize("headers", [{}, {"X-Request-ID": "bad id!"}])
async def test_a_request_id_is_generated_otherwise(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await client.get("/health/live", headers=headers)

    assert GENERATED_ID.fullmatch(response.headers["x-request-id"])


async def test_each_request_gets_one_access_log_line(
    client: httpx.AsyncClient, logs: LogCapture
) -> None:
    await client.get("/api/v1/meta", headers={"X-Request-ID": "req-12345678"})

    (record,) = logs.events("request")
    assert record["level"] == "info"
    assert record["logger"] == "verve.access"
    assert record["request_id"] == "req-12345678"
    assert record["method"] == "GET"
    assert record["path"] == "/api/v1/meta"
    assert record["status"] == 200
    assert record["duration_ms"] >= 0


async def test_healthy_probes_stay_out_of_the_info_log(
    client: httpx.AsyncClient, logs: LogCapture
) -> None:
    await client.get("/health/live")
    await client.get("/health/ready")

    paths = [record["path"] for record in logs.events("request")]
    assert paths == ["/health/ready"]
    assert logs.events("request")[0]["status"] == 503


async def test_security_headers_are_on_every_response(client: httpx.AsyncClient) -> None:
    for response in (await client.get("/api/v1/meta"), await client.get("/nowhere")):
        for name, value in SECURITY_HEADERS:
            assert response.headers[name] == value
        assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert "strict-transport-security" not in response.headers


async def test_the_docs_page_has_no_content_security_policy(client: httpx.AsyncClient) -> None:
    response = await client.get("/docs")

    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_headers_a_route_sets_are_kept(app: FastAPI, run_app: AppRunner) -> None:
    @app.get("/cached")
    async def cached() -> Response:
        return Response("ok", headers={"Cache-Control": "max-age=60"})

    async with run_app(app) as client:
        response = await client.get("/cached")

    assert response.headers["cache-control"] == "max-age=60"


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
async def test_demo_and_prod_send_hsts_and_hide_the_docs(
    make_settings: SettingsMaker, run_app: AppRunner, profile: AppProfile
) -> None:
    settings = make_settings(
        app_profile=profile, database_url=demo_database_url(), jwt_secret=secrets.token_urlsafe(48)
    )
    app = create_app(settings)

    async with run_app(app) as client:
        live = await client.get("/health/live")
        docs = await client.get("/docs")
        schema = await client.get("/openapi.json")

    assert live.headers["strict-transport-security"] == STRICT_TRANSPORT_SECURITY
    assert docs.status_code == 404
    assert schema.status_code == 404


@pytest.mark.parametrize(
    "middleware",
    [RequestContextMiddleware, lambda app: SecurityHeadersMiddleware(app, hsts=True)],
    ids=["request-context", "security-headers"],
)
async def test_other_connection_types_pass_through(
    middleware: Callable[[ASGIApp], ASGIApp],
) -> None:
    seen: list[str] = []

    async def inner(scope: Scope, _receive: Receive, _send: Send) -> None:
        seen.append(scope["type"])

    await middleware(inner)({"type": "lifespan"}, no_message, discard)

    assert seen == ["lifespan"]


async def test_errors_after_the_response_started_are_raised(logs: LogCapture) -> None:
    async def half_sent(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("stream broke")

    scope: Scope = {"type": "http", "method": "GET", "path": "/stream", "headers": []}

    with pytest.raises(RuntimeError, match="stream broke"):
        await RequestContextMiddleware(half_sent)(scope, no_message, discard)

    (record,) = logs.events("request")
    assert record["status"] == 200


async def test_inner_apps_see_the_request_id_in_the_scope() -> None:
    seen: list[str] = []

    async def inner(scope: Scope, _receive: Receive, _send: Send) -> None:
        seen.append(scope["state"]["request_id"])

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"x-request-id", b"req-12345678")],
    }
    await RequestContextMiddleware(inner)(scope, no_message, discard)

    assert seen == ["req-12345678"]
