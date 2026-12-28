"""The worker's metrics endpoint, on `WORKER_METRICS_PORT` inside its container.

`verve worker` starts it only while metrics are on. A `ThreadingHTTPServer` on a daemon thread
serves `GET /metrics` with the API's rules (`METRICS_TOKEN` as a bearer, compared in constant
time, else 401). Before it renders, a scrape refreshes the counts of jobs waiting and running and
of domain events not yet relayed, at most every 15 seconds; they are counted on the server's own
thread, over an engine without a pool, so they never share a connection or an event loop with
the jobs. The job runs themselves are recorded by the `measured(task)` decorator. It binds
`WORKER_METRICS_HOST` (127.0.0.1 unless set; compose sets the container's every interface and
never publishes the port: Prometheus scrapes it on the compose network), and a connection that
sends nothing for 10 seconds is closed, so idle clients cannot keep threads.
"""

import asyncio
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final
from urllib.parse import urlsplit

import structlog

from verve.core.clock import SystemClock
from verve.core.config import TracingSettings, WorkerSettings
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.metrics import metrics
from verve.metrics.instruments import LiveMetrics
from verve.metrics.render import CONTENT_TYPE, scrape_allowed

METRICS_PATH: Final = "/metrics"
# A connection idle this long is closed (the handler's socket timeout).
HANDLER_TIMEOUT_SECONDS: Final = 10
ID_STREAM: Final = "metrics"
THREAD_NAME: Final = "verve-worker-metrics"

log = structlog.get_logger(__name__)


class WorkerEndpoint:
    """What the worker's metrics server serves: the render, guarded by the token.

    Args:
        measured: The worker's live metrics.
        token: `METRICS_TOKEN`, or `None` when none is set.
        sessions: A session factory over a pool-less engine, for the counts; `None` for none.
    """

    def __init__(self, measured: LiveMetrics, token: str | None, sessions: Any) -> None:
        self.measured = measured
        self.token = token
        self.sessions = sessions
        self._lock = threading.Lock()

    def allowed(self, authorization: str | None) -> bool:
        """Tell whether a scrape presented the token (always true without one)."""
        return scrape_allowed(authorization, self.token)

    def render(self) -> bytes:
        """Refresh the counts that are old, then render every metric."""
        if self.sessions is not None:
            # One count at a time; a scrape that waits finds them fresh.
            with self._lock:
                asyncio.run(self.measured.collectors.refresh_worker(self.sessions))
        return self.measured.render()


def _handler(endpoint: WorkerEndpoint) -> type[BaseHTTPRequestHandler]:
    class MetricsHandler(BaseHTTPRequestHandler):
        """Answer `GET /metrics`; every other path is 404."""

        server_version = "verve-worker"
        sys_version = ""
        timeout = HANDLER_TIMEOUT_SECONDS

        def do_GET(self) -> None:
            """Serve the metrics, or 404, or 401 without the token."""
            if urlsplit(self.path).path != METRICS_PATH:
                self._answer(HTTPStatus.NOT_FOUND, b"Not found\n", "text/plain; charset=utf-8")
                return
            if not endpoint.allowed(self.headers.get("Authorization")):
                self._answer(
                    HTTPStatus.UNAUTHORIZED,
                    b"A scrape needs the metrics token.\n",
                    "text/plain; charset=utf-8",
                    {"WWW-Authenticate": "Bearer"},
                )
                return
            self._answer(HTTPStatus.OK, endpoint.render(), CONTENT_TYPE)

        def _answer(
            self,
            status: HTTPStatus,
            body: bytes,
            content_type: str,
            headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the stdlib's name
            """Write nothing: scrapes come every few seconds."""

    return MetricsHandler


def _sessions(settings: TracingSettings) -> Any:
    """A session factory over a pool-less engine for the counts, or `None` without a database."""
    if not isinstance(settings, WorkerSettings):
        return None
    engine = make_engine(settings.database_url.get_secret_value(), pooled=False)
    clock = SystemClock()
    return make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, ID_STREAM))


def start(
    settings: TracingSettings, *, host: str | None = None, port: int | None = None
) -> ThreadingHTTPServer | None:
    """Serve the worker's metrics in the background, as its settings say.

    The server stops when the metrics are shut down.

    Args:
        settings: The worker's settings: the port, the scrape's token and the database.
        host: The address to bind, if not `WORKER_METRICS_HOST`.
        port: The port to bind, if not `WORKER_METRICS_PORT` (0 picks a free one).

    Returns:
        The running server, or `None` when metrics are not kept in this process.
    """
    measured = metrics()
    if not isinstance(measured, LiveMetrics):
        return None
    token = settings.metrics_token.get_secret_value() if settings.metrics_token else None
    endpoint = WorkerEndpoint(measured, token, _sessions(settings))
    bound = settings.worker_metrics_port if port is None else port
    address = settings.worker_metrics_host if host is None else host
    server = ThreadingHTTPServer((address, bound), _handler(endpoint))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name=THREAD_NAME, daemon=True).start()
    measured.attach(lambda: _stop(server))
    log.info("worker_metrics_serving", port=server.server_address[1])
    return server


def _stop(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()
