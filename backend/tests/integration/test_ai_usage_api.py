"""The AI usage card, `GET /admin/ai-usage`: who may read it, and what it counts."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker, bearer
from testkit.ai import ManualTicker
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.ai.llm import Gateway
from verve.core.config import AppProfile
from verve.core.db import libpq_url
from verve.main import create_app
from verve.modules.identity.schemas import Persona

USAGE: Final = "/api/v1/admin/ai-usage"
DAY: Final = "2026-10-26"
# Business time is frozen at the anchor; the providers' day comes from the gateway's ticker.
ANCHOR: Final = date(2026, 10, 26)
TICKER_START: Final = datetime(2026, 10, 26, 9, 15, tzinfo=UTC)
# A successful live call of Priya's kind; each call below changes what differs.
BASE: Final[dict[str, Any]] = {
    "quota_day": DAY,
    "operation": "chat",
    "purpose": "answer",
    "tier": "strong",
    "provider": "groq",
    "model": "qwen/qwen3.8-27b",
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
    # An answer that failed over from gpt-oss-120b to qwen.
    BASE
    | {"operation": "stream", "tokens_in": 1200, "tokens_out": 180, "latency_ms": 2400}
    | {"failover_from": "openai/gpt-oss-120b"},
    # Another, an eval's, answered faster.
    BASE | {"budget_class": "eval", "tokens_in": 800, "tokens_out": 120, "latency_ms": 1400},
    # A 429 on qwen that retries could not get past.
    BASE
    | {"purpose": "rewrite", "tier": "fast", "latency_ms": 300}
    | {"status": "error", "error_class": "rate_limited"},
    # A replayed answer counts against nothing.
    BASE
    | {"mode": "replay", "cassette": "hit", "source": "live", "budget_class": "eval"}
    | {"tokens_in": 900, "tokens_out": 150, "latency_ms": 5},
    # Embedding the library while recording.
    BASE
    | {"operation": "embed", "purpose": "ingest", "tier": "embed", "provider": "workers_ai"}
    | {"model": "@cf/baai/bge-small-en-v1.5", "mode": "replay_or_record", "cassette": "recorded"}
    | {"source": "live", "budget_class": "background", "tokens_in": 4000, "items": 12}
    | {"neurons": 7.364, "latency_ms": 900, "cost_equivalent_usd": 0.000081},
    # No model had quota left: the call names none.
    BASE
    | {"purpose": "rewrite", "tier": "fast", "provider": None, "model": None, "latency_ms": 2}
    | {"status": "error", "error_class": "quota_exhausted"},
    # Yesterday's call is not today's.
    BASE | {"quota_day": "2026-10-25", "tokens_in": 5000, "tokens_out": 500, "latency_ms": 9000},
)
INSERT: Final = (
    f"INSERT INTO ai.llm_calls (created_at, {', '.join(BASE)}) "  # noqa: S608 - names above
    f"VALUES (now(), {', '.join(f'%({column})s' for column in BASE)})"
)


@pytest.fixture
def usage_app(make_settings: SettingsMaker, company: Database, logs: LogCapture) -> FastAPI:
    """The API on a copy of the demo company, with a fake gateway whose UTC day is `DAY`."""
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=ANCHOR, database_url=company.app_url
    )
    gateway = Gateway.fake(ticker=ManualTicker(TICKER_START))
    logs.start()
    return create_app(settings, gateway=gateway)


@pytest.fixture
async def usage_api(usage_app: FastAPI, run_app: AppRunner) -> AsyncIterator[httpx.AsyncClient]:
    async with run_app(usage_app) as client:
        yield client


def add_calls(company: Database) -> None:
    with psycopg.connect(libpq_url(company.owner_url)) as conn, conn.cursor() as cursor:
        cursor.executemany(INSERT, CALLS)


def by_model(usage: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["model"]: entry for entry in usage["models"]}


async def test_hr_and_admins_read_the_card_and_nobody_else(
    usage_app: FastAPI, usage_api: httpx.AsyncClient, company: Database
) -> None:
    people = persona_principals(company.owner_url)

    statuses = {
        persona: (await usage_api.get(USAGE, headers=bearer(usage_app, people[persona])))
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA, Persona.KABIR)
    }

    assert {persona: response.status_code for persona, response in statuses.items()} == {
        Persona.PRIYA: 403,
        Persona.ARJUN: 403,
        Persona.MEERA: 200,
        Persona.KABIR: 200,
    }
    assert (await usage_api.get(USAGE)).status_code == 401


async def test_an_empty_day_counts_nothing_and_says_how_models_are_reached(
    usage_app: FastAPI, usage_api: httpx.AsyncClient, company: Database
) -> None:
    kabir = persona_principals(company.owner_url)[Persona.KABIR]

    response = await usage_api.get(USAGE, headers=bearer(usage_app, kabir))

    assert response.status_code == 200, response.text
    usage = response.json()
    assert (usage["day"], usage["mode"], usage["record_source"]) == (DAY, "fake", "live")
    assert usage["cost_equivalent_usd"] is None
    assert usage["neurons"]["used"] == 0
    assert usage["neurons"]["interactive_reserve"] == pytest.approx(0.4)
    fake_chat = by_model(usage)["fake/extractive-v1"]
    assert fake_chat["provider"] == "fake"
    assert "strong" in fake_chat["tiers"]
    assert (fake_chat["requests"], fake_chat["replayed"], fake_chat["errors"]) == (0, 0, 0)
    assert (fake_chat["p50_ms"], fake_chat["p95_ms"]) == (None, None)
    assert fake_chat["breaker"] == "closed"


async def test_the_card_counts_todays_calls_per_model_with_replays_apart(
    usage_app: FastAPI, usage_api: httpx.AsyncClient, company: Database
) -> None:
    add_calls(company)
    meera = persona_principals(company.owner_url)[Persona.MEERA]

    response = await usage_api.get(USAGE, headers=bearer(usage_app, meera))

    assert response.status_code == 200, response.text
    usage = response.json()
    models = by_model(usage)
    qwen = models["qwen/qwen3.8-27b"]
    assert qwen["provider"] == "groq"
    assert (qwen["requests"], qwen["tokens_in"], qwen["tokens_out"]) == (3, 2000, 300)
    assert qwen["by_class"] == {"interactive": 2, "eval": 1}
    assert (qwen["rate_limited"], qwen["errors"], qwen["failovers"]) == (1, 1, 0)
    assert qwen["replayed"] == 1
    # The latencies of the calls it answered: 1400 and 2400 ms.
    assert qwen["p50_ms"] == 1900
    assert qwen["p95_ms"] == 2350
    assert models["openai/gpt-oss-120b"]["failovers"] == 1
    assert models["openai/gpt-oss-120b"]["requests"] == 0
    bge = models["@cf/baai/bge-small-en-v1.5"]
    assert (bge["requests"], bge["tokens_in"], bge["by_class"]) == (1, 4000, {"background": 1})
    assert usage["neurons"]["used"] == pytest.approx(7.364)
    assert usage["neurons"]["by_class"] == {"background": pytest.approx(7.364)}
    assert usage["cost_equivalent_usd"] == pytest.approx(0.000081)
