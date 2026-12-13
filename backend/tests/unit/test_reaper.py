"""The test kit keeps a connection to the reaper only once the reaper has acknowledged the session.

A fake reaper on localhost stands in for Ryuk, so these run without Docker.
"""

import socket
import threading

import pytest
from testcontainers.core.labels import LABEL_SESSION_ID, SESSION_ID

from testkit import reaper
from testkit.reaper import _acknowledged_connection

LABEL_LINE = f"label={LABEL_SESSION_ID}={SESSION_ID}\r\n".encode()


def fake_reaper(answer: bytes | None) -> tuple[int, list[bytes]]:
    """A one-connection server that reads the label line, then sends `answer` or just hangs up.

    Returns its port and the list the line it received is appended to.
    """
    server = socket.create_server(("127.0.0.1", 0))
    received: list[bytes] = []

    def serve() -> None:
        connection, _ = server.accept()
        with connection:
            received.append(connection.recv(256))
            if answer is not None:
                connection.sendall(answer)
                connection.recv(1)  # stays open until the client closes its side
        server.close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], received


def test_a_connection_is_kept_once_the_reaper_acknowledges_the_session() -> None:
    port, received = fake_reaper(b"ACK\n")

    connection = _acknowledged_connection("127.0.0.1", port)

    assert connection is not None
    assert received == [LABEL_LINE]
    assert connection.gettimeout() is None
    connection.close()


def test_a_connection_that_ends_without_a_reply_is_dropped() -> None:
    port, received = fake_reaper(None)

    assert _acknowledged_connection("127.0.0.1", port) is None
    assert received == [LABEL_LINE]


def test_any_other_reply_is_dropped() -> None:
    port, _ = fake_reaper(b"NOPE\n")

    assert _acknowledged_connection("127.0.0.1", port) is None


def test_nothing_listening_gives_no_connection() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    # The port was just released, so nothing listens on it now.
    assert _acknowledged_connection("127.0.0.1", port) is None


def test_the_held_connection_is_closed_as_the_process_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    ours, theirs = socket.socketpair()
    monkeypatch.setattr(reaper, "_held", [ours])

    reaper._release_held()

    assert reaper._held == []
    assert ours.fileno() == -1
    theirs.close()
