"""Replay determinism: answers recorded once give the same events every time they are replayed.

The fake provider stands in for the live models while J6's questions and the RAG dev split are
recorded into a temporary cassette folder; then two replays, each on a fresh copy of the seeded
database with a fresh gateway, clock and id factory, must give identical event streams once each
event's `ts` and every duration (`*_ms`) are removed.
"""

import asyncio
import random
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest

from testkit.databases import (
    Database,
    Roles,
    copy_database,
    create_database,
    drop_database,
    fetch_all,
)
from testkit.rls import persona_principals, user_context
from verve.ai.llm.gateway import gateway_from_settings
from verve.ai.llm.types import BudgetClass
from verve.ai.rag.schemas import AskRequest
from verve.ai.rag.service import ask
from verve.core.clock import FrozenClock, load_anchor_date
from verve.core.config import AppProfile, LlmMode, LlmSettings, RecordSource
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE
from verve.seed.store import seed_database
from verve_eval.datasets.loader import load_split
from verve_eval.datasets.schema import Split

ANCHOR: Final = load_anchor_date(Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml")
SUITE: Final = "rag-dev"
PUNE_EMPLOYEE: Final = "pune_employee"
J6: Final = (
    ("priya", "Can I carry forward unused sick leave?"),
    ("priya", "What does the manager handbook say about calibration huddles?"),
    ("arjun", "What does the manager handbook say about calibration huddles?"),
)


@dataclass(frozen=True, slots=True)
class Recorded:
    """The seeded database the replays copy, and the folder the recordings went to."""

    template: Database
    cassettes: Path


def questions() -> list[tuple[str, str]]:
    """J6's questions, then every dev item asked by its asker and, for a probe, its control."""
    asked = list(J6)
    for item in load_split(Split.DEV).items:
        asked.append((item.asker.value, item.question))
        if item.control_asker is not None:
            asked.append((item.control_asker.value, item.question))
    return asked


def settings(cassettes: Path, mode: LlmMode) -> LlmSettings:
    return LlmSettings(
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=mode,
        llm_cassette_dir=cassettes,
        llm_cassette_suite=SUITE,
        llm_record_source=RecordSource.FAKE,
    )


def principals(owner_url: str) -> dict[str, Principal]:
    people = {
        persona.value: principal for persona, principal in persona_principals(owner_url).items()
    }
    rows = fetch_all(
        owner_url,
        "SELECT u.id, u.employee_id FROM app.employees e "
        "JOIN app.users u ON u.employee_id = e.id JOIN app.locations l ON l.id = e.location_id "
        "WHERE l.city = 'Pune' AND e.status = 'active' AND u.role = 'employee' AND u.is_active "
        "ORDER BY e.code LIMIT 1",
    )
    user_id, employee_id = rows[0]
    return people | {PUNE_EMPLOYEE: Principal(user_id, employee_id, Role.EMPLOYEE)}


def comparable(value: Any) -> Any:
    """Return an event's JSON without its `ts` and durations, which differ between runs."""
    if isinstance(value, dict):
        return {
            key: comparable(item)
            for key, item in value.items()
            if key != "ts" and not key.endswith("_ms")
        }
    if isinstance(value, list):
        return [comparable(item) for item in value]
    return value


async def ask_all(database: Database, llm: LlmSettings) -> list[list[dict[str, Any]]]:
    """Ask every question on a fresh gateway, clock and id factory; return each answer's events."""
    clock = FrozenClock(ANCHOR)
    ids = IdFactory(clock, random.Random("replay-determinism"), "replay")
    engine = make_engine(database.app_url)
    sessions = make_session_factory(engine, clock=clock, ids=ids)
    gateway = gateway_from_settings(llm, sessions=sessions, redis=None)
    askers = principals(database.owner_url)
    streams: list[list[dict[str, Any]]] = []
    try:
        for asker, question in questions():
            stream = ask(
                sessions,
                user_context(askers[asker]),
                AskRequest(question=question),
                gateway=gateway,
                clock=clock,
                ids=ids,
                settings=llm,
                budget_class=BudgetClass.EVAL,
            )
            streams.append([comparable(event.model_dump(mode="json")) async for event in stream])
    finally:
        await gateway.aclose()
        await engine.dispose()
    return streams


async def seed(database: Database, llm: LlmSettings) -> None:
    gateway = gateway_from_settings(llm, sessions=None, redis=None)
    try:
        await seed_database(
            database.owner_url, seed=DEFAULT_SEED, size=DEFAULT_SIZE, anchor=ANCHOR, gateway=gateway
        )
    finally:
        await gateway.aclose()


@pytest.fixture(scope="module")
def recorded(
    admin_url: str, roles: Roles, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Recorded]:
    """The company seeded while recording, and the dev split's answers recorded on a copy of it."""
    cassettes = tmp_path_factory.mktemp("cassettes")
    recording = settings(cassettes, LlmMode.RECORD)
    template = create_database(admin_url, roles)
    try:
        run_migrations(template.owner_url)
        asyncio.run(seed(template, recording))
        first = copy_database(admin_url, roles, template.name)
        try:
            asyncio.run(ask_all(first, recording))
        finally:
            drop_database(admin_url, first.name)
        yield Recorded(template=template, cassettes=cassettes)
    finally:
        drop_database(admin_url, template.name)


def replay(admin_url: str, roles: Roles, recorded: Recorded) -> list[list[dict[str, Any]]]:
    copy = copy_database(admin_url, roles, recorded.template.name)
    try:
        return asyncio.run(ask_all(copy, settings(recorded.cassettes, LlmMode.REPLAY)))
    finally:
        drop_database(admin_url, copy.name)


def test_two_replays_give_identical_event_streams(
    admin_url: str, roles: Roles, recorded: Recorded
) -> None:
    first = replay(admin_url, roles, recorded)
    second = replay(admin_url, roles, recorded)

    assert len(first) == len(questions())
    assert all(stream and stream[-1]["type"] == "answer.completed" for stream in first)
    assert first == second


def test_the_questions_are_j6_and_the_whole_dev_split() -> None:
    asked = questions()

    assert asked[:3] == list(J6)
    assert len(asked) == len(J6) + 60 + 10
    assert {asker for asker, _ in asked} == {persona.value for persona in Persona} | {PUNE_EMPLOYEE}
