"""What verifying a token costs a request: under 20 ms at the 95th percentile (a timed test).

Two hundred in-process `tools/list` calls with the token verified as usual (a lookup by hash and
the once-a-minute touch) are compared with the same calls with verification stubbed out. Only
the difference counts, so the database's own speed on this machine cancels out.
"""

import statistics
import time
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.mcp import READ_WRITE, client, create_token
from testkit.timing import budget
from verve.mcp import transport
from verve.mcp.auth import authenticate
from verve.mcp.client import McpClient
from verve.modules.identity.access_tokens import VerifiedToken
from verve.modules.identity.schemas import Persona

CALLS: Final = 200
WARM_UP: Final = 20
OVERHEAD_SECONDS: Final = 0.020

type As = Callable[[Persona], dict[str, str]]


def p95(samples: list[float]) -> float:
    """The 95th percentile of the samples."""
    return statistics.quantiles(samples, n=20)[18]


async def timed_lists(mcp: McpClient) -> list[float]:
    """Time `CALLS` tool lists, after a few untimed ones."""
    for _ in range(WARM_UP):
        await mcp.list_tools()
    samples = []
    for _ in range(CALLS):
        started = time.perf_counter()
        await mcp.list_tools()
        samples.append(time.perf_counter() - started)
    return samples


async def test_verifying_the_token_adds_under_20_ms_at_p95(
    api: httpx.AsyncClient,
    as_: As,
    company_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(transport, "TOKEN_LIMIT", 10_000)
    monkeypatch.setattr(transport, "USER_LIMIT", 10_000)
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        verified_samples = await timed_lists(mcp)
        verified = await authenticate(
            company_app.state.sessions, f"Bearer {token}", clock=company_app.state.clock
        )
        assert verified is not None

        async def known(*_: Any, **__: Any) -> VerifiedToken:
            return verified

        async def untouched(*_: Any, **__: Any) -> None:
            return None

        monkeypatch.setattr(transport, "authenticate", known)
        monkeypatch.setattr(transport, "touch_token", untouched)
        stubbed_samples = await timed_lists(mcp)

    overhead = p95(verified_samples) - p95(stubbed_samples)
    assert overhead < budget(OVERHEAD_SECONDS), f"{overhead * 1000:.1f} ms"
