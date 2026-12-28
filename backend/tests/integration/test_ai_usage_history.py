"""The AI usage history, `GET /admin/ai-usage/history`: who reads it, and what it counts per day.

The gateway's UTC day is 2026-10-26, so the default 14 days run from 2026-10-13 to that day. The
usage log of the company copy is emptied, then holds the calls below: each model's calls on
several days, a call before the window and one after the gateway's day, failovers, a rate limit,
an error, a replay and a call that named no model.
"""

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker, bearer
from testkit.ai import ManualTicker
from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import persona_principals, sessions_on, user_context
from verve.ai.llm import Gateway
from verve.ai.llm.types import GatewayStatus, ModelStatus
from verve.ai.llm.usage import usage_history
from verve.core.config import AppProfile, LlmMode, RecordSource
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal
from verve.main import create_app
from verve.modules.identity.schemas import Persona

HISTORY: Final = "/api/v1/admin/ai-usage/history"
ANCHOR: Final = date(2026, 10, 26)
TICKER_START: Final = datetime(2026, 10, 26, 9, 15, tzinfo=UTC)
QWEN: Final = "qwen/qwen3.8-27b"
GPT: Final = "openai/gpt-oss-120b"
FAKE: Final = "fake/extractive-v1"
# A successful live call; each call below changes what differs.
BASE: Final[dict[str, Any]] = {
    "quota_day": "2026-10-26",
    "operation": "chat",
    "purpose": "answer",
    "tier": "strong",
    "provider": "groq",
    "model": QWEN,
    "mode": "live",
    "cassette": "none",
    "source": None,
    "budget_class": "interactive",
    "tokens_in": 0,
    "tokens_out": 0,
    "items": None,
    "neurons": None,
    "latency_ms": 0,
    "retries": 0,
    "failover_from": None,
    "status": "ok",
    "error_class": None,
    "cost_equivalent_usd": None,
}
CALLS: Final = (
    # Today on qwen: an answer, a 429 retries could not pass, a replay that counts against nothing.
    BASE | {"tokens_in": 1000, "tokens_out": 100},
    BASE | {"status": "error", "error_class": "rate_limited"},
    BASE
    | {"mode": "replay", "cassette": "hit", "source": "live", "budget_class": "eval"}
    | {"tokens_in": 900, "tokens_out": 150},
    # A week ago: an answer that failed over from gpt-oss-120b to qwen, and a server error.
    BASE | {"quota_day": "2026-10-20", "tokens_in": 500, "tokens_out": 50, "failover_from": GPT},
    BASE | {"quota_day": "2026-10-20", "status": "error", "error_class": "server_error"},
    # The window's first day, and the day before it.
    BASE | {"quota_day": "2026-10-13", "tokens_in": 10, "tokens_out": 1},
    BASE | {"quota_day": "2026-10-12", "tokens_in": 7000, "tokens_out": 700},
    # A day after the gateway's day is not counted.
    BASE | {"quota_day": "2026-10-27", "tokens_in": 3, "tokens_out": 3},
    # The fake answered a call yesterday.
    BASE
    | {"quota_day": "2026-10-25", "provider": "fake", "model": FAKE, "mode": "fake"}
    | {"tokens_in": 40, "tokens_out": 4},
    # No model had quota left: the call names none.
    BASE
    | {"tier": "fast", "provider": None, "model": None}
    | {"status": "error", "error_class": "quota_exhausted"},
)
INSERT: Final = (
    f"INSERT INTO ai.llm_calls (created_at, {', '.join(BASE)}) "  # noqa: S608 - names above
    f"VALUES (now(), {', '.join(f'%({column})s' for column in BASE)})"
)
ZERO: Final[dict[str, int]] = {
    "requests": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "rate_limited": 0,
    "failovers": 0,
    "errors": 0,
    "replayed": 0,
}


def point(day: str, **counts: int) -> dict[str, Any]:
    return {"day": day} | ZERO | counts


QWEN_14: Final = [
    point("2026-10-13", requests=1, input_tokens=10, output_tokens=1),
    point("2026-10-20", requests=2, input_tokens=500, output_tokens=50, errors=1),
    point("2026-10-26", requests=2, input_tokens=1000, output_tokens=100)
    | {"rate_limited": 1, "errors": 1, "replayed": 1},
]
GPT_14: Final = [point("2026-10-20", failovers=1)]
FAKE_14: Final = [point("2026-10-25", requests=1, input_tokens=40, output_tokens=4)]


@pytest.fixture(scope="module")
def ledger(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the company whose usage log holds only the calls above."""
    copy = copy_database(admin_url, roles, company_template.name)
    with psycopg.connect(libpq_url(copy.owner_url)) as conn, conn.cursor() as cursor:
        cursor.execute("DELETE FROM ai.llm_calls")
        cursor.executemany(INSERT, CALLS)
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(ledger: Database) -> dict[Persona, Principal]:
    return persona_principals(ledger.owner_url)


@pytest.fixture
def history_app(make_settings: SettingsMaker, ledger: Database, logs: LogCapture) -> FastAPI:
    """The API on the copy, with a fake gateway whose UTC day is 2026-10-26."""
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=ANCHOR, database_url=ledger.app_url
    )
    logs.start()
    return create_app(settings, gateway=Gateway.fake(ticker=ManualTicker(TICKER_START)))


@pytest.fixture
async def history_api(history_app: FastAPI, run_app: AppRunner) -> AsyncIterator[httpx.AsyncClient]:
    async with run_app(history_app) as client:
        yield client


async def get_history(
    app: FastAPI, client: httpx.AsyncClient, caller: Principal, **params: Any
) -> dict[str, Any]:
    response = await client.get(HISTORY, headers=bearer(app, caller), params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def by_model(history: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["model"]: entry for entry in history["models"]}


async def test_hr_and_admins_read_the_history_and_nobody_else(
    history_app: FastAPI, history_api: httpx.AsyncClient, principals: dict[Persona, Principal]
) -> None:
    for persona, caller in principals.items():
        response = await history_api.get(HISTORY, headers=bearer(history_app, caller))
        allowed = has_permission(caller, Permission.AI_QUALITY_READ)
        assert response.status_code == (200 if allowed else 403), persona
    assert {
        persona
        for persona, caller in principals.items()
        if has_permission(caller, Permission.AI_QUALITY_READ)
    } == {Persona.MEERA, Persona.ROHAN, Persona.KABIR}
    assert (await history_api.get(HISTORY)).status_code == 401


async def test_the_last_14_days_per_model_and_day(
    history_app: FastAPI, history_api: httpx.AsyncClient, principals: dict[Persona, Principal]
) -> None:
    history = await get_history(history_app, history_api, principals[Persona.KABIR])

    assert history["days"] == 14
    # The gateway's own models first (the fake's), then the others by name.
    assert [entry["model"] for entry in history["models"]] == [FAKE, GPT, QWEN]
    models = by_model(history)
    assert models[QWEN] | {"points": None} == {
        "model": QWEN,
        "provider": "groq",
        "rpd": None,
        "tpd": None,
        "points": None,
    }
    assert models[QWEN]["points"] == QWEN_14
    # Calls only left it: the log names the provider that answered them, not its own.
    assert (models[GPT]["provider"], models[GPT]["rpd"], models[GPT]["tpd"]) == (
        "unknown",
        None,
        None,
    )
    assert models[GPT]["points"] == GPT_14
    assert models[FAKE]["provider"] == "fake"
    assert (models[FAKE]["rpd"], models[FAKE]["tpd"]) == (None, None)
    assert models[FAKE]["points"] == FAKE_14


async def test_more_days_reach_further_back_and_one_day_is_today(
    history_app: FastAPI, history_api: httpx.AsyncClient, principals: dict[Persona, Principal]
) -> None:
    meera = principals[Persona.MEERA]

    month = await get_history(history_app, history_api, meera, days=30)
    today = await get_history(history_app, history_api, meera, days=1)
    longest = await get_history(history_app, history_api, meera, days=90)

    earlier = point("2026-10-12", requests=1, input_tokens=7000, output_tokens=700)
    assert month["days"] == 30
    assert by_model(month)[QWEN]["points"] == [earlier, *QWEN_14]
    assert longest["days"] == 90
    assert by_model(longest)[QWEN]["points"] == [earlier, *QWEN_14]
    assert today["days"] == 1
    assert [entry["model"] for entry in today["models"]] == [QWEN]
    assert by_model(today)[QWEN]["points"] == QWEN_14[-1:]


@pytest.mark.parametrize("days", [0, 91, -1])
async def test_the_days_are_1_to_90(
    history_app: FastAPI,
    history_api: httpx.AsyncClient,
    principals: dict[Persona, Principal],
    days: int,
) -> None:
    caller = principals[Persona.KABIR]

    response = await history_api.get(
        HISTORY, headers=bearer(history_app, caller), params={"days": days}
    )

    assert response.status_code == 422


async def test_an_empty_window_lists_no_model(ledger: Database) -> None:
    status = gateway_status(date(2026, 9, 1), [])

    async with (
        sessions_on(ledger.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        history = await usage_history(session, status, days=14)

    assert (history.days, history.models) == (14, [])


def gateway_status(day: date, models: list[ModelStatus]) -> GatewayStatus:
    return GatewayStatus(
        mode=LlmMode.LIVE,
        record_source=RecordSource.LIVE,
        day=day,
        embedding_model="@cf/baai/bge-small-en-v1.5",
        reranker_model=None,
        models=models,
    )


async def test_the_registry_orders_the_models_and_gives_their_daily_limits(
    ledger: Database,
) -> None:
    status = gateway_status(
        ANCHOR,
        [
            ModelStatus(model="groq/compound", provider="groq", limits={"rpd": 250}),
            ModelStatus(
                model=QWEN, provider="groq", limits={"rpm": 30, "rpd": 1000, "tpd": 500_000}
            ),
            ModelStatus(model=GPT, provider="groq", limits={"rpd": 1000}),
        ],
    )

    async with (
        sessions_on(ledger.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        history = await usage_history(session, status, days=14)

    # A listed model without calls is left out; one the registry does not list comes after.
    assert [(entry.model, entry.provider, entry.rpd, entry.tpd) for entry in history.models] == [
        (QWEN, "groq", 1000, 500_000),
        (GPT, "groq", 1000, None),
        (FAKE, "fake", None, None),
    ]
    assert [entry.model_dump(mode="json") for entry in history.models[0].points] == QWEN_14


async def test_people_without_the_permission_see_no_calls_in_the_log(ledger: Database) -> None:
    status = gateway_status(ANCHOR, [])
    priya = persona_principals(ledger.owner_url)[Persona.PRIYA]

    async with (
        sessions_on(ledger.app_url) as sessions,
        transaction(sessions, user_context(priya)) as session,
    ):
        history = await usage_history(session, status, days=90)

    assert history.models == []
