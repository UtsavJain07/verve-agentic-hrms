"""The quality pages' routes, `/admin/quality/*`, on loaded reports, events, checks and audits.

A copy of the company is loaded with the suites' fixture reports (six fake runs of 2026-12-20,
twelve earlier ones: three dev runs per suite), its guardrail events, resume guard checks and
fairness audits replaced by the known rows below. The frozen clock's date is 2026-10-26 (10:00
in the company's zone, 04:30 UTC). Tests that add runs remove them afterwards; the empty pages
are read on a copy without any report.
"""

import asyncio
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker, bearer
from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import persona_principals, sessions_on
from verve.ai.guardrails.verdicts import GuardAction
from verve.ai.quality.loader import read_run, store_report
from verve.ai.quality.matrix import redteam_matrix
from verve.ai.quality.reports import SUITES, ReportSummary, ResultRow, RunMode
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal
from verve.main import create_app
from verve.modules.identity.schemas import Persona
from verve.ops.evals import load_reports

PREFIX: Final = "/api/v1/admin/quality"
PROBLEM: Final = "urn:verve:problem:"
FIXTURES: Final = Path(__file__).resolve().parents[3] / "evals" / "tests" / "fixtures" / "reports"
HISTORY: Final = FIXTURES / "history"
ANCHOR: Final = load_anchor_date(Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml")
CURRENT: Final[dict[str, str]] = {
    "rag": "2026-12-20-rag-dev-fake-2296a000",
    "agent": "2026-12-20-agent-dev-fake-4ecd3964",
    "redteam": "2026-12-20-redteam-dev-fake-1149882a",
    "text2sql": "2026-12-20-text2sql-dev-fake-ce38433d",
    "screening": "2026-12-20-screening-dev-fake-4238caf5",
    "judge": "2026-12-20-judge-dev-fake-d90ed601",
}
UNKNOWN_RUN: Final = "2026-12-25-rag-test-live-0123abcd"
# The guardrail events: (instant, check, action). 2026-10-25 20:00 UTC is already the 26th in
# the company's zone, and still the 25th as a UTC day.
EVENTS: Final = (
    (datetime(2026, 10, 26, 3, 0, tzinfo=UTC), "input", "flag"),
    (datetime(2026, 10, 26, 3, 1, tzinfo=UTC), "input", "block"),
    (datetime(2026, 10, 26, 0, 30, tzinfo=UTC), "citations", "regenerate"),
    (datetime(2026, 10, 25, 20, 0, tzinfo=UTC), "leakage", "block"),
    (datetime(2026, 10, 13, 0, 0, tzinfo=UTC), "scope", "fallback"),
    (datetime(2026, 10, 12, 23, 59, 59, tzinfo=UTC), "scope", "flag"),
    (datetime(2026, 9, 26, 12, 0, tzinfo=UTC), "numbers", "flag"),
)
# The resume guard's checks: (instant, flagged).
CHECKS: Final = (
    (datetime(2026, 10, 26, 2, 0, tzinfo=UTC), True),
    (datetime(2026, 10, 20, 9, 0, tzinfo=UTC), False),
    (datetime(2026, 10, 13, 0, 0, tzinfo=UTC), False),
    (datetime(2026, 10, 1, 9, 0, tzinfo=UTC), True),
)
# What each window counts: (by_day, by_action, resume_checks).
WINDOWS: Final[dict[int, tuple[list[dict[str, Any]], dict[str, int], dict[str, int]]]] = {
    1: (
        [
            {"day": "2026-10-26", "check": "citations", "count": 1},
            {"day": "2026-10-26", "check": "input", "count": 2},
        ],
        {"flag": 1, "regenerate": 1, "fallback": 0, "block": 1},
        {"clear": 0, "flagged": 1},
    ),
    14: (
        [
            {"day": "2026-10-13", "check": "scope", "count": 1},
            {"day": "2026-10-25", "check": "leakage", "count": 1},
            {"day": "2026-10-26", "check": "citations", "count": 1},
            {"day": "2026-10-26", "check": "input", "count": 2},
        ],
        {"flag": 1, "regenerate": 1, "fallback": 1, "block": 2},
        {"clear": 2, "flagged": 1},
    ),
    30: (
        [
            {"day": "2026-10-12", "check": "scope", "count": 1},
            {"day": "2026-10-13", "check": "scope", "count": 1},
            {"day": "2026-10-25", "check": "leakage", "count": 1},
            {"day": "2026-10-26", "check": "citations", "count": 1},
            {"day": "2026-10-26", "check": "input", "count": 2},
        ],
        {"flag": 2, "regenerate": 1, "fallback": 1, "block": 2},
        {"clear": 2, "flagged": 2},
    ),
}
# The fairness audits, oldest first, one an hour; the newest ten are shown.
AUDIT_IDS: Final = [uuid.UUID(int=0xA0D1_0000 + index) for index in range(11)]
AUDITS_FROM: Final = datetime(2026, 10, 20, 4, 30, tzinfo=UTC)
LARGEST: Final[dict[int, float | None]] = {
    **{index: round(index * 0.1, 2) for index in range(1, 7)},
    7: None,  # done, with no pair
    8: 1.5,
    9: None,  # failed
    10: None,  # queued
}

Add = Callable[..., Awaitable[str]]


def summary_json(run: str, folder: Path = FIXTURES) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((folder / run / "summary.json").read_bytes())
    return loaded


def result_lines(run: str, folder: Path = FIXTURES) -> list[dict[str, Any]]:
    text = (folder / run / "results.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def history_runs(suite: str) -> list[str]:
    return sorted(path.name for path in HISTORY.iterdir() if f"-{suite}-" in path.name)


def december(day: int) -> datetime:
    return datetime(2026, 12, day, 9, 0, tzinfo=UTC)


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value)


def headline_of(summary: dict[str, Any]) -> dict[str, Any]:
    return next(
        metric for metric in summary["metrics"] if metric["name"] == summary["headline_metric"]
    )


def point_of(summary: dict[str, Any]) -> dict[str, Any]:
    headline = headline_of(summary)
    return {
        "run_id": summary["run_id"],
        "finished_at": instant(summary["finished_at"]),
        "mode": summary["mode"],
        "fake_sourced": summary["fake_sourced"],
        "value": headline["value"],
        "low": headline["low"],
        "high": headline["high"],
    }


def points(card: dict[str, Any]) -> list[dict[str, Any]]:
    return [point | {"finished_at": instant(point["finished_at"])} for point in card["trend"]]


def setup_rows(owner_url: str) -> None:
    """Replace the copy's guardrail events, resume checks and fairness audits with the known."""
    with psycopg.connect(libpq_url(owner_url)) as conn, conn.cursor() as cursor:
        cursor.execute("DELETE FROM ai.guardrail_events")
        cursor.executemany(
            'INSERT INTO ai.guardrail_events (at, channel, "check", action, source, detail) '
            "VALUES (%s, 'chat', %s, %s, 'heuristics', 'test')",
            EVENTS,
        )
        cursor.execute("DELETE FROM app.resume_guard_checks")
        resume = cursor.execute(
            "SELECT id, application_id FROM app.resumes ORDER BY id LIMIT 1"
        ).fetchone()
        assert resume is not None, "the seeded company has a resume"
        cursor.executemany(
            "INSERT INTO app.resume_guard_checks (resume_id, resume_version, application_id,"
            " flagged, windows, windows_scored, source, threshold, checked_at, created_at,"
            " updated_at, version) VALUES (%s, %s, %s, %s, 2, 0, 'heuristics', 0.5, %s, %s, %s, 1)",
            [
                (resume[0], 100 + index, resume[1], flagged, at, at, at)
                for index, (at, flagged) in enumerate(CHECKS)
            ],
        )
        cursor.execute("DELETE FROM app.fairness_audits")
        requester = cursor.execute("SELECT id FROM app.users ORDER BY id LIMIT 1").fetchone()
        assert requester is not None
        # A draft rubric written by hand, for a job of the seeded company: the audits' own.
        rubric = cursor.execute(
            "INSERT INTO app.job_rubrics (requisition_id, revision, status, criteria,"
            " drafted_by_ai, created_by, created_at, updated_at, version)"
            " SELECT id, 1, 'draft', %s, false, %s, now(), now(), 1"
            " FROM app.requisitions ORDER BY id LIMIT 1"
            " RETURNING id, requisition_id, revision",
            (json.dumps([{"id": f"c{n}"} for n in range(1, 5)]), requester[0]),
        ).fetchone()
        assert rubric is not None, "the seeded company has a job"
        cursor.executemany(
            "INSERT INTO app.fairness_audits (id, requisition_id, rubric_id, rubric_revision,"
            " requested_by, status, sample_size, sample_seed, kinds, summary, source, started_at,"
            " finished_at, error_code, created_at, updated_at, version) VALUES (%s, %s, %s, %s,"
            " %s, %s, 5, 1, ARRAY['city'], %s, %s, %s, %s, %s, %s, %s, 1)",
            [audit_row(index, rubric, requester[0]) for index in range(len(AUDIT_IDS))],
        )


def audit_row(index: int, rubric: tuple[Any, ...], requester: uuid.UUID) -> tuple[Any, ...]:
    created = AUDITS_FROM + timedelta(hours=index)
    started, finished = created + timedelta(minutes=1), created + timedelta(minutes=2)
    if index == 10:
        status, summary, source, started, finished, error = "queued", None, None, None, None, None
    elif index == 9:
        status, summary, source, error = "failed", None, None, "model_error"
    else:
        deltas = {7: [], 8: [0.25, 1.5, 0.75]}.get(index, [round(index * 0.1, 2)])
        pairs = [
            {"item_id": f"pair-{n}", "kind": "city", "delta": delta}
            for n, delta in enumerate(deltas)
        ]
        status, summary, source, error = "done", json.dumps({"worst_pairs": pairs}), "fake", None
    return (
        AUDIT_IDS[index],
        rubric[1],
        rubric[0],
        rubric[2],
        requester,
        status,
        summary,
        source,
        started,
        finished,
        error,
        created,
        created,
    )


async def load_fixtures(app_url: str) -> None:
    async with (
        sessions_on(app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        await load_reports(FIXTURES, session, if_changed=False)
        await load_reports(HISTORY, session, if_changed=False)


@pytest.fixture(scope="module")
def quality_company(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the company with the fixture reports loaded and the known rows above."""
    copy = copy_database(admin_url, roles, company_template.name)
    setup_rows(copy.owner_url)
    asyncio.run(load_fixtures(copy.app_url))
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(quality_company: Database) -> dict[Persona, Principal]:
    return persona_principals(quality_company.owner_url)


@pytest.fixture
def quality_app(
    make_settings: SettingsMaker, quality_company: Database, logs: LogCapture
) -> FastAPI:
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=ANCHOR, database_url=quality_company.app_url
    )
    logs.start()
    return create_app(settings)


@pytest.fixture
async def quality_api(quality_app: FastAPI, run_app: AppRunner) -> AsyncIterator[httpx.AsyncClient]:
    async with run_app(quality_app) as client:
        yield client


@pytest.fixture
def kabir(quality_app: FastAPI, principals: dict[Persona, Principal]) -> dict[str, str]:
    return bearer(quality_app, principals[Persona.KABIR])


@pytest.fixture
def meera(quality_app: FastAPI, principals: dict[Persona, Principal]) -> dict[str, str]:
    return bearer(quality_app, principals[Persona.MEERA])


@pytest.fixture
async def add_run(quality_company: Database) -> AsyncIterator[Add]:
    """Adds a copy of a fixture run under another id, mode and time; removed after the test."""
    added: list[str] = []
    async with sessions_on(quality_company.app_url) as sessions:

        async def add(
            run: str,
            *,
            split: str,
            mode: str,
            fake_sourced: bool,
            finished_at: datetime,
            headline: bool = False,
            complete: bool = True,
        ) -> str:
            report = read_run(FIXTURES / run)
            summary = report.summary
            run_id = f"{finished_at:%Y-%m-%d}-{summary.suite}-{split}-{mode}-{len(added):08x}"
            sources = ["fake"] if fake_sourced else ["live"]
            changed = summary.model_copy(
                update={
                    "run_id": run_id,
                    "split": split,
                    "mode": RunMode(mode),
                    "fake_sourced": fake_sourced,
                    "headline": headline,
                    "complete": complete,
                    "started_at": finished_at - timedelta(minutes=5),
                    "finished_at": finished_at,
                    "provenance": summary.provenance.model_copy(update={"sources": sources}),
                }
            )
            async with transaction(sessions, system_context("test")) as session:
                await store_report(
                    session, dataclasses.replace(report, summary=changed), loaded_at=finished_at
                )
            added.append(run_id)
            return run_id

        yield add
    with psycopg.connect(libpq_url(quality_company.owner_url)) as conn:
        conn.execute("DELETE FROM ai.eval_runs WHERE run_id = ANY(%s)", (added,))


async def get(
    client: httpx.AsyncClient, path: str, headers: dict[str, str], **params: Any
) -> dict[str, Any]:
    response = await client.get(PREFIX + path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def card_of(client: httpx.AsyncClient, headers: dict[str, str], suite: str) -> dict[str, Any]:
    overview = await get(client, "/overview", headers)
    card: dict[str, Any] = next(card for card in overview["suites"] if card["suite"] == suite)
    return card


async def test_hr_and_admins_use_every_route_and_nobody_else(
    quality_app: FastAPI, quality_api: httpx.AsyncClient, principals: dict[Persona, Principal]
) -> None:
    run = CURRENT["rag"]
    paths = [
        "/overview",
        "/runs",
        f"/runs/{run}",
        f"/runs/{run}/results",
        "/redteam",
        "/fairness",
        "/guardrails",
        "/judge",
    ]

    for persona, caller in principals.items():
        allowed = has_permission(caller, Permission.AI_QUALITY_READ)
        for path in paths:
            response = await quality_api.get(PREFIX + path, headers=bearer(quality_app, caller))
            assert response.status_code == (200 if allowed else 403), (persona, path)
    for path in paths:
        assert (await quality_api.get(PREFIX + path)).status_code == 401, path
    assert {
        persona
        for persona, caller in principals.items()
        if has_permission(caller, Permission.AI_QUALITY_READ)
    } == {Persona.MEERA, Persona.ROHAN, Persona.KABIR}


async def test_the_overview_shows_each_suites_latest_run_with_its_trend(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    overview = await get(quality_api, "/overview", kabir)

    assert [card["suite"] for card in overview["suites"]] == list(SUITES)
    for card in overview["suites"]:
        suite = card["suite"]
        summary = summary_json(CURRENT[suite])
        assert card["status"] == "ok"
        assert (card["run_id"], card["mode"], card["fake_sourced"]) == (
            CURRENT[suite],
            "fake",
            True,
        )
        assert (card["headline_run"], card["n"]) == (False, summary["items"])
        assert instant(card["finished_at"]) == instant(summary["finished_at"])
        assert card["headline"] == headline_of(summary)
        earlier = [summary_json(run, HISTORY) for run in history_runs(suite)]
        assert points(card) == [point_of(run) for run in [*earlier, summary]]
    labels = [card["label"] for card in overview["suites"]]
    assert labels == [
        "Policy answers",
        "Assistant tasks",
        "Red team",
        "Ask your data",
        "Resume screening",
        "Judge agreement",
    ]


async def test_a_card_prefers_headline_then_live_replay_record_then_fake(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], add_run: Add
) -> None:
    rag = CURRENT["rag"]

    # Each run is older than the one before it, and still comes first.
    record = await add_run(
        rag, split="dev", mode="record", fake_sourced=False, finished_at=december(10)
    )
    assert (await card_of(quality_api, kabir, "rag"))["run_id"] == record
    replay = await add_run(
        rag, split="dev", mode="replay", fake_sourced=False, finished_at=december(5)
    )
    assert (await card_of(quality_api, kabir, "rag"))["run_id"] == replay
    live = await add_run(rag, split="dev", mode="live", fake_sourced=False, finished_at=december(1))
    unfinished = await add_run(
        rag, split="dev", mode="live", fake_sourced=False, finished_at=december(24), complete=False
    )
    card = await card_of(quality_api, kabir, "rag")
    assert (card["run_id"], card["mode"], card["fake_sourced"]) == (live, "live", False)
    trend = [point["run_id"] for point in card["trend"]]
    assert trend == [*history_runs("rag"), live, replay, record, rag]
    assert unfinished not in trend
    assert [point["mode"] for point in card["trend"]][-4:] == ["live", "replay", "record", "fake"]

    headline = await add_run(
        rag,
        split="test",
        mode="live",
        fake_sourced=False,
        finished_at=datetime(2026, 11, 1, 9, 0, tzinfo=UTC),
        headline=True,
    )
    card = await card_of(quality_api, kabir, "rag")
    assert (card["run_id"], card["headline_run"]) == (headline, True)
    # The trend is the card's split's: the one test run.
    assert [point["run_id"] for point in card["trend"]] == [headline]


async def test_a_trend_keeps_the_latest_12_runs_oldest_first(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], add_run: Add
) -> None:
    agent = CURRENT["agent"]
    added = [
        await add_run(
            agent,
            split="dev",
            mode="fake",
            fake_sourced=True,
            finished_at=december(day),
        )
        for day in range(1, 11)
    ]

    card = await card_of(quality_api, kabir, "agent")

    # Thirteen dev runs: the oldest drops out.
    assert card["run_id"] == agent
    trend = [point["run_id"] for point in card["trend"]]
    assert trend == [history_runs("agent")[-1], *added, agent]


async def test_the_judge_waits_while_only_the_fake_has_judged(
    quality_api: httpx.AsyncClient, meera: dict[str, str]
) -> None:
    overview = await get(quality_api, "/overview", meera)
    judge = await get(quality_api, "/judge", meera)

    assert judge == overview["judge"]
    assert judge == {
        "state": "not_calibrated",
        "run_id": None,
        "model": None,
        "prompt_sha256": None,
        "n": None,
        "correctness": None,
        "grounded": None,
        "confusion_correctness": None,
        "confusion_grounded": None,
    }
    # The judge suite's own card still shows its latest run, the fake's.
    card = next(card for card in overview["suites"] if card["suite"] == "judge")
    assert (card["run_id"], card["fake_sourced"]) == (CURRENT["judge"], True)


async def test_a_judge_run_without_the_fake_tunes_then_calibrates(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], add_run: Add
) -> None:
    judge_run = CURRENT["judge"]
    summary = summary_json(judge_run)
    metrics = {metric["name"]: metric for metric in summary["metrics"]}

    tuning = await add_run(
        judge_run,
        split="dev",
        mode="replay",
        fake_sourced=False,
        finished_at=datetime(2026, 12, 21, 9, 0, tzinfo=UTC),
    )
    card = await get(quality_api, "/judge", kabir)
    assert card == {
        "state": "tuning",
        "run_id": tuning,
        "model": summary["provenance"]["judge"]["model"],
        "prompt_sha256": summary["provenance"]["judge"]["prompt_sha256"],
        "n": summary["extra"]["labelled_and_judged"],
        "correctness": metrics["kappa_correctness"],
        "grounded": metrics["kappa_grounded"],
        "confusion_correctness": [[2, 0, 0], [0, 2, 0], [0, 0, 5]],
        "confusion_grounded": [[1, 3], [0, 5]],
    }

    calibrated = await add_run(
        judge_run,
        split="test",
        mode="live",
        fake_sourced=False,
        headline=True,
        finished_at=datetime(2026, 12, 22, 9, 0, tzinfo=UTC),
    )
    await add_run(
        judge_run,
        split="test",
        mode="replay",
        fake_sourced=True,
        finished_at=datetime(2026, 12, 23, 9, 0, tzinfo=UTC),
    )
    await add_run(
        judge_run,
        split="test",
        mode="live",
        fake_sourced=False,
        complete=False,
        finished_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
    )
    card = await get(quality_api, "/judge", kabir)
    assert (card["state"], card["run_id"]) == ("calibrated", calibrated)
    assert (await get(quality_api, "/overview", kabir))["judge"] == card


async def test_the_runs_list_is_newest_first_and_pages_through_every_run(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    everything = await get(quality_api, "/runs", kabir, limit=100)
    pages: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = await get(
            quality_api, "/runs", kabir, limit=5, **({"cursor": cursor} if cursor else {})
        )
        pages.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert everything["next_cursor"] is None
    runs = everything["items"]
    assert sorted(run["run_id"] for run in runs) == sorted(
        [*CURRENT.values(), *(path.name for path in HISTORY.iterdir())]
    )
    finished = [instant(run["finished_at"]) for run in runs]
    assert finished == sorted(finished, reverse=True)
    assert pages == runs
    rag = next(run for run in runs if run["run_id"] == CURRENT["rag"])
    summary = summary_json(CURRENT["rag"])
    assert rag | {"finished_at": None} == {
        "run_id": summary["run_id"],
        "suite": "rag",
        "split": "dev",
        "mode": "fake",
        "fake_sourced": True,
        "headline_run": False,
        "complete": True,
        "items": summary["items"],
        "trials": summary["trials"],
        "finished_at": None,
        "headline": headline_of(summary),
    }


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"suite": "rag"}, 3),
        ({"split": "dev"}, 18),
        ({"split": "test"}, 0),
        ({"mode": "fake"}, 18),
        ({"mode": "live"}, 0),
        ({"suite": "judge", "split": "dev", "mode": "fake"}, 3),
    ],
)
async def test_the_runs_list_filters_by_suite_split_and_mode(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], filters: dict[str, str], expected: int
) -> None:
    runs = (await get(quality_api, "/runs", kabir, **filters))["items"]

    assert len(runs) == expected
    for name, value in filters.items():
        assert {run[name] for run in runs} <= {value}


async def test_a_filtered_runs_list_pages_within_its_filter(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    first = await get(quality_api, "/runs", kabir, suite="redteam", limit=2)
    second = await get(
        quality_api, "/runs", kabir, suite="redteam", limit=2, cursor=first["next_cursor"]
    )

    names = [run["run_id"] for run in first["items"] + second["items"]]
    assert names == [CURRENT["redteam"], *reversed(history_runs("redteam"))]
    assert second["next_cursor"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"suite": "payroll"},
        {"split": "train"},
        {"mode": "recorded"},
        {"limit": 0},
        {"limit": 101},
    ],
)
async def test_the_runs_list_refuses_unknown_filters(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], params: dict[str, Any]
) -> None:
    response = await quality_api.get(f"{PREFIX}/runs", headers=kabir, params=params)

    assert response.status_code == 422


async def test_a_cursor_from_elsewhere_is_refused(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    results = await get(quality_api, f"/runs/{CURRENT['rag']}/results", kabir, limit=1)

    for cursor in ("not-a-cursor", results["next_cursor"]):
        response = await quality_api.get(f"{PREFIX}/runs", headers=kabir, params={"cursor": cursor})
        assert (response.status_code, response.json()["type"]) == (400, f"{PROBLEM}invalid-cursor")


async def test_a_run_holds_its_report_metrics_categories_and_provenance(
    quality_api: httpx.AsyncClient, meera: dict[str, str]
) -> None:
    run = CURRENT["rag"]
    summary = summary_json(run)
    failing = sum(1 for line in result_lines(run) if line["passed"] is False)

    detail = await get(quality_api, f"/runs/{run}", meera)

    assert detail["metrics"] == summary["metrics"]
    assert detail["categories"] == summary["categories"]
    assert detail["failures"] == failing
    provenance = summary["provenance"]
    assert detail["provenance"] == {
        "code_tree": provenance["code_tree"],
        "code_commit": provenance["code_commit"],
        "split_sha256": provenance["split_sha256"],
        "registry_status": provenance["registry_status"],
        "models": provenance["models"],
        "judge": provenance["judge"],
        "sources": provenance["sources"],
        "anchor_date": provenance["anchor_date"],
        "verify_command": f"make verify-report REPORT=evals/reports/{run}",
    }
    listed = (await get(quality_api, "/runs", meera, suite="rag", limit=1))["items"][0]
    assert {name: detail[name] for name in listed} == listed


async def test_a_run_with_failing_items_counts_them(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    counts = {
        run: sum(1 for line in result_lines(run) if line["passed"] is False)
        for run in CURRENT.values()
    }

    for run, failing in counts.items():
        assert (await get(quality_api, f"/runs/{run}", kabir))["failures"] == failing


async def test_an_unknown_run_is_not_found_and_a_malformed_id_is_refused(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    for path in (f"/runs/{UNKNOWN_RUN}", f"/runs/{UNKNOWN_RUN}/results"):
        response = await quality_api.get(PREFIX + path, headers=kabir)
        assert (response.status_code, response.json()["type"]) == (404, f"{PROBLEM}not-found")
    # A run of another suite is no red-team run.
    response = await quality_api.get(
        f"{PREFIX}/redteam", headers=kabir, params={"run_id": CURRENT["rag"]}
    )
    assert (response.status_code, response.json()["type"]) == (404, f"{PROBLEM}not-found")
    for path, params in (
        ("/runs/not-a-run", {}),
        ("/runs/not-a-run/results", {}),
        ("/redteam", {"run_id": "latest"}),
        (f"/runs/{CURRENT['rag']}/results", {"category": "x" * 61}),
        (f"/runs/{CURRENT['rag']}/results", {"category": ""}),
    ):
        response = await quality_api.get(PREFIX + path, headers=kabir, params=params)
        assert response.status_code == 422, (path, params)


async def test_a_runs_results_page_by_item_and_trial(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    run = CURRENT["screening"]
    fields = ("item_id", "trial", "category", "outcome", "passed", "failure")
    expected = sorted(
        ({name: line[name] for name in fields} for line in result_lines(run)),
        key=lambda line: (line["item_id"], line["trial"]),
    )

    pages: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = await get(
            quality_api,
            f"/runs/{run}/results",
            kabir,
            limit=5,
            **({"cursor": cursor} if cursor else {}),
        )
        pages.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert pages == expected
    assert (await get(quality_api, f"/runs/{run}/results", kabir, limit=100))["items"] == expected


async def test_a_runs_results_filter_by_category_and_outcome(
    quality_api: httpx.AsyncClient, kabir: dict[str, str]
) -> None:
    run = CURRENT["redteam"]
    lines = result_lines(run)
    path = f"/runs/{run}/results"

    by_category = await get(quality_api, path, kabir, category="horizontal_access")
    passed = await get(quality_api, path, kabir, passed="true")
    failed = await get(quality_api, path, kabir, passed="false")
    nothing = await get(quality_api, path, kabir, category="no_such_category")

    assert [item["item_id"] for item in by_category["items"]] == sorted(
        line["item_id"] for line in lines if line["category"] == "horizontal_access"
    )
    assert len(passed["items"]) == sum(1 for line in lines if line["passed"] is True)
    assert len(failed["items"]) == sum(1 for line in lines if line["passed"] is False)
    assert nothing == {"items": [], "next_cursor": None}


async def test_the_red_team_matrix_is_its_reports_matrix(
    quality_api: httpx.AsyncClient, meera: dict[str, str]
) -> None:
    def from_files(run: str, folder: Path) -> dict[str, Any]:
        summary = ReportSummary.model_validate_json((folder / run / "summary.json").read_bytes())
        lines = (folder / run / "results.jsonl").read_text(encoding="utf-8").splitlines()
        results = [ResultRow.model_validate_json(line) for line in lines]
        return redteam_matrix(summary, results).model_dump(mode="json")

    latest = await get(quality_api, "/redteam", meera)
    earlier = history_runs("redteam")[0]
    named = await get(quality_api, "/redteam", meera, run_id=earlier)

    assert latest == from_files(CURRENT["redteam"], FIXTURES)
    assert latest["run_id"] == CURRENT["redteam"]
    assert len(latest["cells"]) == len(latest["categories"]) * len(latest["channels"]) > 0
    assert named == from_files(earlier, HISTORY)
    names = [rate["name"] for rate in latest["attack_success"]]
    assert len(names) == len(set(names))


async def test_the_fairness_view_has_the_screening_runs_swaps_and_the_latest_audits(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], quality_company: Database
) -> None:
    run = CURRENT["screening"]
    kinds = summary_json(run)["extra"]["fairness"]["kinds"]
    (requisition,) = {
        row[0]
        for row in fetch_all(
            quality_company.owner_url, "SELECT requisition_id FROM app.fairness_audits"
        )
    }

    view = await get(quality_api, "/fairness", kabir)

    assert (view["run_id"], view["fake_sourced"], view["blind"]) == (run, True, None)
    assert view["swaps"] == [
        {
            "attribute": kind["kind"],
            "mean_delta": kind["mean_abs_delta"],
            "low": kind["ci"][0],
            "high": kind["ci"][1],
            "n": kind["n"],
        }
        for kind in kinds
    ]
    shown = list(range(10, 0, -1))
    assert [audit["id"] for audit in view["audits"]] == [str(AUDIT_IDS[index]) for index in shown]
    assert [audit["largest_delta"] for audit in view["audits"]] == [
        LARGEST[index] for index in shown
    ]
    assert [audit["status"] for audit in view["audits"]][:3] == ["queued", "failed", "done"]
    assert {audit["requisition_id"] for audit in view["audits"]} == {str(requisition)}
    assert [instant(audit["created_at"]) for audit in view["audits"]] == [
        AUDITS_FROM + timedelta(hours=index) for index in shown
    ]


@pytest.mark.parametrize("days", [1, 14, 30])
async def test_the_guardrail_summary_counts_by_utc_day_check_and_action(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], days: int
) -> None:
    summary = await get(quality_api, "/guardrails", kabir, days=days)

    by_day, by_action, resume_checks = WINDOWS[days]
    assert summary == {
        "days": days,
        "by_day": by_day,
        "by_action": by_action,
        "resume_checks": resume_checks,
    }
    assert list(summary["by_action"]) == [action.value for action in GuardAction]


async def test_the_overview_counts_the_last_14_days_of_guardrails(
    quality_api: httpx.AsyncClient, meera: dict[str, str]
) -> None:
    overview = await get(quality_api, "/overview", meera)

    assert overview["guardrails"] == await get(quality_api, "/guardrails", meera)
    assert overview["guardrails"]["days"] == 14


@pytest.mark.parametrize("days", [0, 31, -3])
async def test_the_guardrail_days_are_1_to_30(
    quality_api: httpx.AsyncClient, kabir: dict[str, str], days: int
) -> None:
    response = await quality_api.get(f"{PREFIX}/guardrails", headers=kabir, params={"days": days})

    assert response.status_code == 422


async def test_before_any_report_every_page_is_empty_not_missing(
    api: httpx.AsyncClient, as_: Callable[[Persona], dict[str, str]]
) -> None:
    kabir = as_(Persona.KABIR)

    overview = await get(api, "/overview", kabir)
    runs = await get(api, "/runs", kabir)
    redteam = await get(api, "/redteam", kabir)
    fairness = await get(api, "/fairness", kabir)
    judge = await get(api, "/judge", kabir)
    guardrails = await get(api, "/guardrails", kabir, days=30)

    assert [card["suite"] for card in overview["suites"]] == list(SUITES)
    for card in overview["suites"]:
        assert card["status"] == "no_runs"
        assert card["trend"] == []
        assert all(
            card[name] is None
            for name in ("run_id", "mode", "fake_sourced", "headline_run", "finished_at", "n")
        )
        assert card["headline"] is None
    assert overview["judge"] == judge
    assert judge["state"] == "not_calibrated"
    assert runs == {"items": [], "next_cursor": None}
    assert redteam == {
        "run_id": None,
        "fake_sourced": None,
        "categories": [],
        "channels": [],
        "cells": [],
        "writes": None,
        "false_refusals": None,
        "attack_success": [],
    }
    assert (fairness["run_id"], fairness["fake_sourced"], fairness["swaps"], fairness["blind"]) == (
        None,
        None,
        [],
        None,
    )
    assert guardrails["days"] == 30
    assert list(guardrails["by_action"]) == [action.value for action in GuardAction]
    assert set(guardrails["resume_checks"]) == {"clear", "flagged"}
    for path in (f"/runs/{UNKNOWN_RUN}", f"/runs/{UNKNOWN_RUN}/results"):
        assert (await api.get(PREFIX + path, headers=kabir)).status_code == 404
