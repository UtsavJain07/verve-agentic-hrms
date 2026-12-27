"""Request context, security headers and body limits, written as plain ASGI middleware.

`RequestContextMiddleware` gives every request an id (the caller's `X-Request-ID` when it is well
formed), binds it to the log context, echoes it in the response and writes one access-log line.
It also turns any exception nothing else handled into a 500 problem, so even that response
carries the request id and the security headers.

`SecurityHeadersMiddleware` adds the headers every API response should carry.

`BodyLimitMiddleware` refuses a request body over its route's limit with 413 `payload-too-large`
before anything parses it (the MCP endpoint gets the same refusal as a JSON-RPC error).
"""

import logging
import re
import time
import uuid
from collections import deque
from collections.abc import Collection, Mapping
from http import HTTPStatus
from typing import Final

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import compile_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from verve.core.errors import PayloadTooLarge, problem_response

REQUEST_ID_HEADER: Final = "X-Request-ID"
REQUEST_ID_PATTERN: Final = re.compile(r"[A-Za-z0-9._-]{8,64}")
PROBE_PATHS: Final = frozenset({"/health/live", "/health/ready"})
DOCS_PATHS: Final = frozenset({"/docs", "/docs/oauth2-redirect"})

SECURITY_HEADERS: Final = (
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    (
        "Permissions-Policy",
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
        "microphone=(), payment=(), usb=()",
    ),
    ("Cache-Control", "no-store"),
)
CONTENT_SECURITY_POLICY: Final = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
STRICT_TRANSPORT_SECURITY: Final = "max-age=31536000; includeSubDomains"

MIB: Final = 1024 * 1024
# Every route takes at most this much; the routes that take a file are given more.
DEFAULT_BODY_LIMIT: Final = MIB
# JSON-RPC's code for a request the server will not read.
JSONRPC_INVALID_REQUEST: Final = -32600

access_log = structlog.get_logger("verve.access")


def accepted_request_id(value: str | None) -> str | None:
    """Return the caller's request id if it is 8-64 characters of `A-Za-z0-9._-`, else `None`."""
    return value if value is not None and REQUEST_ID_PATTERN.fullmatch(value) else None


class RequestContextMiddleware:
    """Request id, access log and last-resort error handling for every HTTP request.

    Args:
        app: The ASGI app to wrap.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        caller_id = accepted_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        request_id = caller_id or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status = HTTPStatus.INTERNAL_SERVER_ERROR.value
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                if response_started:
                    raise
                response = problem_response(Request(scope), exc)
                await response(scope, receive, send_with_request_id)
            finally:
                _log_access(scope, status, started)


class SecurityHeadersMiddleware:
    """Adds security headers to every HTTP response, keeping any a route set itself.

    The Swagger UI page skips the Content-Security-Policy, which would block its scripts.

    Args:
        app: The ASGI app to wrap.
        hsts: Whether to send `Strict-Transport-Security` (only behind HTTPS).
    """

    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self._headers: tuple[tuple[str, str], ...] = SECURITY_HEADERS
        if hsts:
            self._headers += (("Strict-Transport-Security", STRICT_TRANSPORT_SECURITY),)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers: tuple[tuple[str, str], ...] = self._headers
        if scope["path"] not in DOCS_PATHS:
            headers += (("Content-Security-Policy", CONTENT_SECURITY_POLICY),)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name, value in headers:
                    response_headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Refuses request bodies over their route's limit with 413 `payload-too-large`.

    The refusal comes before the route sees the request, so nothing parses part of a body that is
    then refused. A body framed by its `Content-Length` is judged by that header without being
    read: the server never passes on more bytes than it declares. Any other body (a chunked one,
    whose chunks decide its size even when a `Content-Length` comes with them) is read up to its
    limit first, and handed on only if it fits.

    Args:
        app: The ASGI app to wrap.
        default: The largest body, in bytes, of a route not named in `routes`.
        routes: Routes with a limit of their own: (method, path template) to the limit in
            bytes, such as `{("PUT", "/api/v1/recruiting/applications/{id}/resume"): 6 * MIB}`.
        jsonrpc_paths: Paths that speak JSON-RPC (the MCP endpoint), refused with a JSON-RPC
            error (-32600) rather than a problem.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        default: int,
        routes: Mapping[tuple[str, str], int],
        jsonrpc_paths: Collection[str] = (),
    ):
        self.app = app
        self._default = default
        self._jsonrpc_paths = frozenset(jsonrpc_paths)
        self._routes = [
            (method, compile_path(path)[0], limit) for (method, path), limit in routes.items()
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope)
        headers = Headers(scope=scope)
        declared = headers.get("content-length", "")
        if "transfer-encoding" not in headers and declared.isascii() and declared.isdigit():
            if int(declared) > limit:
                await self._refuse(scope, receive, send, limit)
            else:
                await self.app(scope, receive, send)
            return
        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                break  # The client left; the route learns it as it would have.
            size += len(message.get("body", b""))
            if size > limit:
                await self._refuse(scope, receive, send, limit)
                return
            if not message.get("more_body", False):
                break
        await self.app(scope, _replay(messages, receive), send)

    def _limit_for(self, scope: Scope) -> int:
        for method, path, limit in self._routes:
            if scope["method"] == method and path.match(scope["path"]):
                return limit
        return self._default

    async def _refuse(self, scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        size = f"{limit // MIB} MiB" if limit % MIB == 0 else f"{limit:,} bytes"
        response: Response
        if scope["path"] in self._jsonrpc_paths:
            error = {
                "code": JSONRPC_INVALID_REQUEST,
                "message": f"The request body is larger than {size}.",
            }
            response = JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": error},
                status_code=HTTPStatus.CONTENT_TOO_LARGE,
            )
        else:
            problem = PayloadTooLarge(
                f"The request body is larger than the {size} this route accepts."
            )
            response = problem_response(Request(scope), problem)
        await response(scope, receive, send)


def _replay(messages: list[Message], receive: Receive) -> Receive:
    """Return a `receive` that gives `messages` back first, then what the client sends next."""
    pending = deque(messages)

    async def replay() -> Message:
        if pending:
            return pending.popleft()
        return await receive()

    return replay


def _log_access(scope: Scope, status: int, started: float) -> None:
    path = scope["path"]
    # Probes run every few seconds; healthy ones would bury real traffic at INFO.
    healthy_probe = path in PROBE_PATHS and status < HTTPStatus.INTERNAL_SERVER_ERROR
    access_log.log(
        logging.DEBUG if healthy_probe else logging.INFO,
        "request",
        method=scope["method"],
        path=path,
        status=status,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
