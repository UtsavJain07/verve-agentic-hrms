"""Make sure Ryuk, the testcontainers reaper, knows this test session before any container starts.

testcontainers starts Ryuk next to the first container and sends it the session's label, so that
Ryuk removes the session's containers once the session's connections close, even when pytest is
killed. It sends the label without waiting for Ryuk's reply. On Docker Desktop a connection made
the moment Ryuk has started can be accepted by the port forwarder and never reach Ryuk; the session
then runs with no reaper at all, and a killed run leaves its containers behind. `hold_reaper` closes
that gap with a connection of its own, kept only once Ryuk has acknowledged the label on it.
"""

import atexit
import contextlib
import socket
import time
from typing import Final

from testcontainers.core.config import testcontainers_config
from testcontainers.core.container import Reaper
from testcontainers.core.labels import LABEL_SESSION_ID, SESSION_ID

RYUK_PORT: Final = 8080
ATTEMPTS: Final = 20
REPLY_TIMEOUT_SECONDS: Final = 2.0
PAUSE_SECONDS: Final = 0.5

# Open until the process ends: Ryuk waits while any of the session's connections is open, and
# removes the session's containers a few seconds after the last one closes.
_held: list[socket.socket] = []


@atexit.register
def _release_held() -> None:
    """Close the held connection as the process ends.

    The operating system would close it anyway (and does when the process is killed); closing it
    here keeps Python from warning about an unclosed socket at the end of every run.
    """
    while _held:
        _held.pop().close()


def hold_reaper() -> None:
    """Register this session with Ryuk on a connection Ryuk has acknowledged (once per process).

    Does nothing when the reaper is turned off (`TESTCONTAINERS_RYUK_DISABLED=true`).

    Raises:
        RuntimeError: If Ryuk acknowledges none of the attempts, so that a session never runs
            without a reaper unnoticed.
    """
    if testcontainers_config.ryuk_disabled or _held:
        return
    Reaper.get_instance()
    ryuk = Reaper._container
    assert ryuk is not None, "testcontainers started no reaper"
    host = ryuk.get_container_host_ip()
    port = ryuk.get_exposed_port(RYUK_PORT)
    for _ in range(ATTEMPTS):
        connection = _acknowledged_connection(host, port)
        if connection is not None:
            _held.append(connection)
            return
        time.sleep(PAUSE_SECONDS)
    raise RuntimeError(
        f"Ryuk at {host}:{port} never acknowledged this test session, so a killed run could leave "
        "its containers behind. Is Docker running normally?"
    )


def _acknowledged_connection(host: str, port: int) -> socket.socket | None:
    """A connection on which Ryuk has answered the session's label with ACK, or None."""
    try:
        connection = socket.create_connection((host, port), timeout=REPLY_TIMEOUT_SECONDS)
    except OSError:
        return None
    reply = b""
    # A connection the forwarder dropped fails here, or ends without a reply: both mean "retry".
    with contextlib.suppress(OSError):
        connection.sendall(f"label={LABEL_SESSION_ID}={SESSION_ID}\r\n".encode())
        while not reply.endswith(b"\n"):
            chunk = connection.recv(16)
            if not chunk:
                break
            reply += chunk
    if reply.strip() == b"ACK":
        connection.settimeout(None)
        return connection
    connection.close()
    return None
