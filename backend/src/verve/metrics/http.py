"""The API's request metrics: a pure ASGI middleware, added outermost while metrics are on.

Per request it counts the method, the matched route's template and the status class, times the
response, and keeps the requests in flight. The method label is one of the seven standard methods,
or `other`: the server accepts any token as a method, so a raw one would let a client fill the
series and push real traffic into the SDK's overflow. The route label is the template the router
matched (`/api/v1/people/{employee_id}`), never the path itself, and `other` when no route matched,
so the series stay bounded. `/metrics` and `/health/*` are left out. A response that starts as
`text/event-stream` is a stream: it leaves the in-flight count for `verve_sse_connections` until it
ends, and its duration is not recorded (it lasts as long as the client stays).
"""

import time
from collections.abc import MutableMapping
from typing import Any, Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from verve.metrics import metrics
from verve.metrics.instruments import OTHER_ROUTE

# Where FastAPI keeps the route it chose, with its full template (its router's prefix included);
# FastAPI's own telemetry reads the same.
FASTAPI_SCOPE: Final = "fastapi"
EFFECTIVE_ROUTE: Final = "effective_route_context"
EXCLUDED_PATHS: Final = frozenset({"/metrics"})
EXCLUDED_PREFIX: Final = "/health/"
EVENT_STREAM: Final = b"text/event-stream"
SERVER_ERROR: Final = 500
METHODS: Final = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
OTHER_METHOD: Final = "other"


def route_of(scope: MutableMapping[str, Any]) -> str:
    """Name the route a request matched: its full template, or `other`.

    FastAPI records the route it chose with its router's prefix (`/api/v1/people/{employee_id}`);
    a plain Starlette route is read from the scope's `route`.

    Args:
        scope: The request's ASGI scope, after routing.

    Returns:
        The route's path template, such as `/api/v1/people/{employee_id}`, or `other`.
    """
    fastapi_scope = scope.get(FASTAPI_SCOPE)
    chosen = fastapi_scope.get(EFFECTIVE_ROUTE) if isinstance(fastapi_scope, dict) else None
    for source in (getattr(chosen, "starlette_route", None), chosen, scope.get("route")):
        template = getattr(source, "path_format", None)
        if isinstance(template, str) and template:
            return template
    return OTHER_ROUTE


def method_of(scope: MutableMapping[str, Any]) -> str:
    """Name a request's method for the labels: a standard method, or `other`.

    Args:
        scope: The request's ASGI scope.

    Returns:
        `GET`, `HEAD`, `POST`, `PUT`, `PATCH`, `DELETE` or `OPTIONS`, else `other`.
    """
    method = str(scope.get("method", "GET"))
    return method if method in METHODS else OTHER_METHOD


def is_excluded(path: str) -> bool:
    """Tell whether a path is left out of the request metrics.

    Args:
        path: The request's path.

    Returns:
        True for `/metrics` and `/health/*`.
    """
    return path in EXCLUDED_PATHS or path.startswith(EXCLUDED_PREFIX) or path == "/health"


def _is_stream(message: Message) -> bool:
    for name, value in message.get("headers", ()):
        if name.lower() == b"content-type":
            return bytes(value).lower().startswith(EVENT_STREAM)
    return False


class MetricsMiddleware:
    """Count, time and keep in flight the API's HTTP requests.

    Args:
        app: The application it wraps.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one request, recording its metrics; anything but HTTP passes through.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        if scope["type"] != "http" or is_excluded(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        measured = metrics()
        method = method_of(scope)
        started = time.perf_counter()
        status = SERVER_ERROR
        stream: str | None = None
        measured.in_flight(1)

        async def watched(message: Message) -> None:
            nonlocal status, stream
            if message["type"] == "http.response.start":
                status = int(message.get("status", SERVER_ERROR))
                if _is_stream(message):
                    stream = route_of(scope)
                    measured.in_flight(-1)
                    measured.sse_connections(stream, 1)
            await send(message)

        try:
            await self.app(scope, receive, watched)
        finally:
            if stream is None:
                measured.in_flight(-1)
                seconds: float | None = time.perf_counter() - started
            else:
                measured.sse_connections(stream, -1)
                seconds = None
            measured.http_request(method, route_of(scope), status, seconds)
