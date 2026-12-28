"""The request metrics' method label: the seven standard methods, anything else as `other`."""

import asyncio
from typing import Final

import pytest
from starlette.types import Message, Receive, Scope, Send

from verve.core.config import TracingSettings
from verve.metrics import configure_metrics
from verve.metrics.http import METHODS, OTHER_METHOD, MetricsMiddleware, method_of

# More made-up methods than the SDK keeps series for, so a raw label would overflow.
INVENTED_METHODS: Final = 2100


def on() -> TracingSettings:
    return TracingSettings(_env_file=None, metrics_enabled=True)


async def ok(_scope: Scope, _receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def request(app: MetricsMiddleware, method: str) -> None:
    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message: Message) -> None:
        return None

    scope: Scope = {"type": "http", "method": method, "path": "/api/v1/people", "headers": []}
    await app(scope, receive, send)


@pytest.mark.parametrize("method", sorted(METHODS))
def test_a_standard_method_keeps_its_name(method: str) -> None:
    assert method_of({"method": method}) == method


@pytest.mark.parametrize("method", ["M0", "get", "PROPFIND", "BREW", "", "G" * 200])
def test_any_other_method_is_other(method: str) -> None:
    assert method_of({"method": method}) == OTHER_METHOD


def test_invented_methods_cannot_push_real_traffic_into_the_overflow() -> None:
    measured = configure_metrics(on(), "verve-api")
    assert measured is not None
    app = MetricsMiddleware(ok)
    try:

        async def flood() -> None:
            for index in range(INVENTED_METHODS):
                await request(app, f"M{index}")
            await request(app, "GET")

        asyncio.run(flood())
        text = measured.render().decode()
    finally:
        measured.shutdown()

    totals = [line for line in text.splitlines() if line.startswith("verve_http_requests_total")]
    assert any('method="GET"' in line for line in totals)
    others = [line for line in totals if f'method="{OTHER_METHOD}"' in line]
    assert others
    assert others[0].endswith(f" {INVENTED_METHODS}")
    assert not [line for line in totals if 'method="M' in line]
    # No unlabelled overflow point: every sample carries its labels.
    assert all(line.startswith("verve_http_requests_total{") for line in totals)
