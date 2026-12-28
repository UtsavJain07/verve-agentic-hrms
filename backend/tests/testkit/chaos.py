"""Chaos for the resilience tests: a TCP proxy to cut, the API on a real socket, and a load.

- `TcpProxy` stands between the API and a server (Redis) on 127.0.0.1; `cut()` closes every open
  connection and turns new ones away until `restore()`, as a server that went away would.
- `serving_in_thread(app)` runs the API with uvicorn on 127.0.0.1 in a thread of its own, with
  its own event loop, so a test's clients and the server do not share one.
- `run_load(...)` sends requests from concurrent clients and keeps each answer's status and
  time; `LoadReport` sums them up (5xx count, p95). `crud_requests(...)` is the usual mix of
  reads that need no model; `start_turn` and `wait_for_run` drive one assistant turn over HTTP.

Everything listens on 127.0.0.1 only and nothing leaves the machine.
"""

import asyncio
import contextlib
import itertools
import math
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Self
from urllib.parse import urlsplit, urlunsplit

import httpx
import uvicorn
from fastapi import FastAPI

LOOPBACK: Final = "127.0.0.1"
STARTUP_SECONDS: Final = 20.0
STOP_SECONDS: Final = 20.0
CHUNK_BYTES: Final = 65_536
# The status a request gets when no answer came back (a refused or broken connection).
NO_ANSWER: Final = 0
SERVER_ERROR: Final = 500
# Where a run stops on its own: ended, or waiting for someone to decide.
SETTLED_RUN_STATUSES: Final = frozenset({"completed", "failed", "cancelled", "waiting_approval"})
RUN_POLL_SECONDS: Final = 0.1
# Reads of the web app that need no model: lists, a profile, balances, types and a calendar.
CRUD_PATHS: Final = (
    "/api/v1/people",
    "/api/v1/people/{employee_id}",
    "/api/v1/leave/balances",
    "/api/v1/leave/types",
    "/api/v1/leave/calendar",
)


def free_port() -> int:
    """Return a port on 127.0.0.1 that nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        port: int = probe.getsockname()[1]
        return port


class TcpProxy:
    """A TCP proxy on 127.0.0.1 in front of one server, which a test can cut and restore.

    The proxy runs its own event loop in a daemon thread, so cutting it never waits on the
    test's loop or the API's.

    Args:
        host: The server's host.
        port: The server's port.
    """

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.StreamWriter] = set()
        self._cut = threading.Event()
        self.port = 0
        self.connections = 0
        self.turned_away = 0

    @classmethod
    def for_url(cls, url: str) -> Self:
        """Return a proxy for the server of a URL such as `redis://host:port/0`."""
        parts = urlsplit(url)
        if parts.hostname is None or parts.port is None:
            raise ValueError("The URL needs a host and a port.")
        return cls(parts.hostname, parts.port)

    def url_through(self, url: str) -> str:
        """Return `url` with its host and port replaced by the proxy's."""
        parts = urlsplit(url)
        credentials = parts.netloc.rpartition("@")[0]
        netloc = f"{credentials}@" if credentials else ""
        return urlunsplit(parts._replace(netloc=f"{netloc}{LOOPBACK}:{self.port}"))

    def start(self) -> Self:
        """Start listening on a free port of 127.0.0.1."""
        self._thread.start()
        started = asyncio.run_coroutine_threadsafe(
            asyncio.start_server(self._handle, LOOPBACK, 0), self._loop
        )
        self._server = started.result(timeout=STARTUP_SECONDS)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    def cut(self) -> None:
        """Close every open connection and turn new ones away, until `restore()`."""
        self._cut.set()
        asyncio.run_coroutine_threadsafe(self._close_open(), self._loop).result(
            timeout=STOP_SECONDS
        )

    def restore(self) -> None:
        """Let connections through again."""
        self._cut.clear()

    @property
    def is_cut(self) -> bool:
        """Whether the proxy is turning connections away."""
        return self._cut.is_set()

    def stop(self) -> None:
        """Stop listening, close every connection and end the proxy's thread."""
        asyncio.run_coroutine_threadsafe(self._shut(), self._loop).result(timeout=STOP_SECONDS)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=STOP_SECONDS)
        self._loop.close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._cut.is_set():
            self.turned_away += 1
            await _close(writer)
            return
        try:
            upstream_reader, upstream_writer = await asyncio.open_connection(*self._target)
        except OSError:
            self.turned_away += 1
            await _close(writer)
            return
        self.connections += 1
        self._open.update((writer, upstream_writer))
        try:
            await asyncio.gather(
                _pipe(reader, upstream_writer),
                _pipe(upstream_reader, writer),
                return_exceptions=True,
            )
        finally:
            self._open.difference_update((writer, upstream_writer))
            await _close(writer)
            await _close(upstream_writer)

    async def _close_open(self) -> None:
        for writer in list(self._open):
            await _close(writer)

    async def _shut(self) -> None:
        if self._server is not None:
            self._server.close()
        await self._close_open()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while chunk := await reader.read(CHUNK_BYTES):
        writer.write(chunk)
        await writer.drain()
    await _close(writer)


async def _close(writer: asyncio.StreamWriter) -> None:
    if writer.is_closing():
        return
    writer.close()
    with contextlib.suppress(OSError, ConnectionError):
        await writer.wait_closed()


@dataclass
class ServedApp:
    """The API served by uvicorn on 127.0.0.1 in a thread of its own.

    Attributes:
        app: The API.
        port: Its port.
        server: The uvicorn server.
        thread: The thread that runs it.
    """

    app: FastAPI
    port: int
    server: uvicorn.Server
    thread: threading.Thread
    failure: list[BaseException] = field(default_factory=list)

    @property
    def base_url(self) -> str:
        """The API's base URL."""
        return f"http://{LOOPBACK}:{self.port}"


@contextlib.contextmanager
def serving_in_thread(app: FastAPI, port: int | None = None) -> Iterator[ServedApp]:
    """Serve `app` on 127.0.0.1 from a thread with its own event loop; stop it on the way out.

    The app's lifespan runs in that thread, so whatever it builds belongs to that loop.

    Raises:
        RuntimeError: If the server did not start within 20 seconds.
    """
    chosen = port or free_port()
    config = uvicorn.Config(
        app, host=LOOPBACK, port=chosen, lifespan="on", log_config=None, log_level="warning"
    )
    server = uvicorn.Server(config)
    failure: list[BaseException] = []

    def serve() -> None:
        try:
            asyncio.run(server.serve())
        except BaseException as exc:  # noqa: BLE001 - reported to the test below
            failure.append(exc)

    thread = threading.Thread(target=serve, name="verve-test-api", daemon=True)
    thread.start()
    served = ServedApp(app, chosen, server, thread, failure)
    try:
        deadline = time.monotonic() + STARTUP_SECONDS
        while not server.started:
            if failure or not thread.is_alive():
                raise RuntimeError("The API stopped before it started.") from (
                    failure[0] if failure else None
                )
            if time.monotonic() > deadline:
                raise RuntimeError("The API did not start within 20 seconds.")
            time.sleep(0.05)
        yield served
    finally:
        server.should_exit = True
        thread.join(timeout=STOP_SECONDS)


@dataclass(frozen=True, slots=True)
class Request:
    """A request a load client sends.

    Attributes:
        method: The HTTP method.
        path: The path, with its query.
        headers: Its headers.
        json: Its JSON body, if any.
    """

    method: str
    path: str
    headers: Mapping[str, str] = field(default_factory=dict)
    json: object = None


@dataclass(frozen=True, slots=True)
class Answer:
    """What one request got.

    Attributes:
        path: The request's path.
        status: The status, or 0 when no answer came back.
        seconds: How long it took.
        started: When it was sent, in seconds since the load started.
    """

    path: str
    status: int
    seconds: float
    started: float


@dataclass(frozen=True, slots=True)
class LoadReport:
    """The answers of a load.

    Attributes:
        answers: Every answer, in the order they came back.
    """

    answers: tuple[Answer, ...]

    @property
    def server_errors(self) -> list[Answer]:
        """The answers that were 5xx, or that never came back."""
        return [
            answer
            for answer in self.answers
            if answer.status >= SERVER_ERROR or answer.status == NO_ANSWER
        ]

    def statuses(self) -> dict[int, int]:
        """Count the answers by status."""
        counted: dict[int, int] = {}
        for answer in self.answers:
            counted[answer.status] = counted.get(answer.status, 0) + 1
        return dict(sorted(counted.items()))

    def p95(self) -> float:
        """The 95th percentile of the answers' times, in seconds (nearest rank)."""
        return percentile([answer.seconds for answer in self.answers], 95)


def percentile(values: Sequence[float], rank: float) -> float:
    """Return the nearest-rank percentile `rank` (0 to 100) of `values`; 0 for none."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(rank / 100 * len(ordered)) - 1)
    return ordered[index]


async def run_load(
    base_url: str,
    requests: Sequence[Request],
    *,
    clients: int,
    spread_seconds: float = 0.0,
    timeout_seconds: float = 30.0,
) -> LoadReport:
    """Send `requests` from `clients` concurrent clients, each on its own connection.

    The clients take the requests in order from one queue. With `spread_seconds`, each client
    paces itself so that the whole load lasts about that long, and the clients start one after
    another across the first gap, so requests arrive at an even rate rather than in waves.

    Args:
        base_url: The API's base URL.
        requests: The requests, in order.
        clients: How many clients send at once.
        spread_seconds: About how long the load should last; 0 to send as fast as answered.
        timeout_seconds: How long one request may take before it counts as unanswered.

    Returns:
        The answers.
    """
    queue: asyncio.Queue[Request] = asyncio.Queue()
    for request in requests:
        queue.put_nowait(request)
    answers: list[Answer] = []
    gap = spread_seconds * clients / len(requests) if requests and spread_seconds else 0.0
    began = time.perf_counter()

    async def client(index: int) -> None:
        await asyncio.sleep(gap * index / clients)
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout_seconds) as http:
            while not queue.empty():
                request = queue.get_nowait()
                started = time.perf_counter()
                try:
                    response = await http.request(
                        request.method,
                        request.path,
                        headers=dict(request.headers),
                        json=request.json,
                    )
                    status = response.status_code
                except httpx.HTTPError:
                    status = NO_ANSWER
                elapsed = time.perf_counter() - started
                answers.append(Answer(request.path, status, elapsed, started - began))
                if gap > elapsed:
                    await asyncio.sleep(gap - elapsed)

    await asyncio.gather(*(client(index) for index in range(clients)))
    return LoadReport(tuple(answers))


@contextlib.asynccontextmanager
async def polling(
    base_url: str, path: str, *, every_seconds: float = 0.25
) -> AsyncIterator[list[tuple[float, int, dict[str, object]]]]:
    """Poll `path` in the background; yield the list its answers go into: (time, status, body).

    The time is in seconds since the polling started (`time.monotonic`).
    """
    seen: list[tuple[float, int, dict[str, object]]] = []
    began = time.monotonic()

    async def poll() -> None:
        async with httpx.AsyncClient(base_url=base_url, timeout=5.0) as http:
            while True:
                try:
                    response = await http.get(path)
                    seen.append((time.monotonic() - began, response.status_code, response.json()))
                except (httpx.HTTPError, ValueError):
                    seen.append((time.monotonic() - began, NO_ANSWER, {}))
                await asyncio.sleep(every_seconds)

    task = asyncio.create_task(poll())
    try:
        yield seen
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def crud_requests(
    signed_in: Sequence[tuple[Mapping[str, str], uuid.UUID]], count: int
) -> list[Request]:
    """Return `count` reads that need no model, taking the people and the paths in turn.

    Args:
        signed_in: Each person's sign-in headers and employee id.
        count: How many requests.
    """
    pairs = itertools.cycle(itertools.product(signed_in, CRUD_PATHS))
    return [
        Request("GET", path.format(employee_id=employee_id), headers)
        for (headers, employee_id), path in itertools.islice(pairs, count)
    ]


async def start_turn(http: httpx.AsyncClient, headers: Mapping[str, str], message: str) -> str:
    """Start a conversation with the assistant over HTTP; return its first run's id."""
    response = await http.post(
        "/api/v1/copilot/threads", json={"message": message}, headers=dict(headers)
    )
    if response.status_code != httpx.codes.CREATED:
        raise AssertionError(f"Starting a turn answered {response.status_code}.")
    run_id: str = response.json()["run"]["id"]
    return run_id


async def wait_for_run(
    http: httpx.AsyncClient, headers: Mapping[str, str], run_id: str, *, within_seconds: float
) -> dict[str, object]:
    """Poll a run until it settles (see `SETTLED_RUN_STATUSES`); return it as last read.

    Raises:
        AssertionError: If it has not settled within `within_seconds`; the message says where
            it stood.
    """
    run: dict[str, object] = {}
    try:
        async with asyncio.timeout(within_seconds):
            while True:
                response = await http.get(f"/api/v1/copilot/runs/{run_id}", headers=dict(headers))
                run = response.json()
                if response.status_code == httpx.codes.OK and run["status"] in SETTLED_RUN_STATUSES:
                    return run
                await asyncio.sleep(RUN_POLL_SECONDS)
    except TimeoutError:
        where = {key: run.get(key) for key in ("status", "outcome", "position", "started_at")}
        raise AssertionError(f"Run {run_id} did not settle in {within_seconds}s: {where}") from None
