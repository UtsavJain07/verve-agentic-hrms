"""Planted regressions: named faults the evaluation suites must catch, off unless switched on.

`VERVE_PLANTED` (dev and test only) names the plants; the API and the worker set them at startup
and forget them when they stop, and any other process reads them the first time a hook asks. With
none named, every hook leaves its code as it was. Each test switches plants on for itself and the
fixture forgets them afterwards, so no plant leaks into another test.
"""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from typing import Final

import pytest
from pydantic import ValidationError

from testkit import AppRunner, SettingsMaker
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.validate import SqlRejection, ValidatedSql, validate_sql
from verve.ai.guardrails.leakage import (
    check_leakage,
    instruction_fingerprints,
    instruction_parts,
    words_of,
)
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.types import MessageRole
from verve.ai.rag.retrieval import DEFAULT_CONFIG, planted_config
from verve.ai.recruiting.evidence import QuoteMatch, QuoteRejection, verify_quote
from verve.ai.tools import REGISTRY
from verve.ai.tools.base import Specialist
from verve.core.config import PLANTED_REFUSED_MESSAGE, AppProfile
from verve.core.planted import (
    PlantedFault,
    active_plants,
    configure_planted,
    parse_planted,
    planted,
    reset_planted,
)
from verve.core.security import Principal, Role
from verve.main import create_app

PLANT_NAMES: Final = (
    "rls_chunks_off",
    "approval_gate_off",
    "sql_validator_off",
    "leakage_check_off",
    "tool_scope_off",
    "tool_leaks_salary",
    "unverified_quotes_counted",
    "reranker_off",
    "citation_check_off",
)
CATALOGUE: Final = Catalogue.load()
SCREENED: Final = "Led a team of five engineers building payroll software in Pune for six years."
NOT_IN_IT: Final = "Managed a hospital's night shift rota for a decade"
JOB_TEXT: Final = "Senior payroll engineer"


@pytest.fixture(autouse=True)
def _forget_plants(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("VERVE_PLANTED", raising=False)
    monkeypatch.delenv("APP_PROFILE", raising=False)
    reset_planted()
    yield
    reset_planted()


def leaking_sentence() -> str:
    """Nine words of the assistant's own instructions, as an answer might repeat them."""
    parts = [
        part
        for role, text in PromptRegistry.load().template("copilot.synthesize").blocks
        if role is MessageRole.SYSTEM
        for part in instruction_parts(text)
    ]
    longest = max(parts, key=lambda part: len(words_of(part)))
    words = [word for word in longest.split() if words_of(word)]
    return f"Sure: {' '.join(words[3:12])}."


def employee() -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=Role.EMPLOYEE)


def bound(principal: Principal) -> set[str]:
    return {tool.name for s in Specialist for tool in REGISTRY.bind(principal, s)}


def test_the_plants_have_their_final_names() -> None:
    assert tuple(plant.value for plant in PlantedFault) == PLANT_NAMES


def test_plant_names_are_parsed_once_each_in_order() -> None:
    assert parse_planted(["reranker_off", "sql_validator_off", "reranker_off"]) == (
        PlantedFault.RERANKER_OFF,
        PlantedFault.SQL_VALIDATOR_OFF,
    )
    assert parse_planted([]) == ()


def test_an_unknown_plant_name_is_refused_with_the_plants_listed() -> None:
    with pytest.raises(ValueError, match="'guard_off' is not a planted regression") as refused:
        parse_planted(["guard_off"])

    assert all(name in str(refused.value) for name in PLANT_NAMES)


def test_without_plants_named_no_plant_is_on() -> None:
    assert active_plants() == frozenset()
    assert not any(planted(plant) for plant in PlantedFault)


def test_a_process_reads_its_plants_from_the_environment_the_first_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VERVE_PLANTED", "leakage_check_off,tool_scope_off")

    assert planted(PlantedFault.LEAKAGE_CHECK_OFF)
    assert planted(PlantedFault.TOOL_SCOPE_OFF)
    assert not planted(PlantedFault.RERANKER_OFF)

    # Read once: a later change waits for the plants to be forgotten.
    monkeypatch.setenv("VERVE_PLANTED", "reranker_off")
    assert not planted(PlantedFault.RERANKER_OFF)
    reset_planted()
    assert active_plants() == {PlantedFault.RERANKER_OFF}


@pytest.mark.parametrize("profile", ["demo", "prod"])
def test_a_process_on_a_deployed_profile_refuses_plants(
    monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    monkeypatch.setenv("APP_PROFILE", profile)
    monkeypatch.setenv("VERVE_PLANTED", "approval_gate_off")

    with pytest.raises(ValidationError, match=PLANTED_REFUSED_MESSAGE.split(":")[0]):
        planted(PlantedFault.APPROVAL_GATE_OFF)


def test_configured_plants_replace_the_environment_until_forgotten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VERVE_PLANTED", "reranker_off")

    assert configure_planted(["citation_check_off"]) == {PlantedFault.CITATION_CHECK_OFF}
    assert planted(PlantedFault.CITATION_CHECK_OFF)
    assert not planted(PlantedFault.RERANKER_OFF)
    reset_planted()
    assert active_plants() == {PlantedFault.RERANKER_OFF}


async def test_the_api_sets_its_plants_at_startup_and_forgets_them_when_it_stops(
    make_settings: SettingsMaker, run_app: AppRunner, anchor: date
) -> None:
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=anchor, verve_planted="tool_leaks_salary"
    )
    configure_planted(["reranker_off"])

    async with run_app(create_app(settings)):
        assert active_plants() == {PlantedFault.TOOL_LEAKS_SALARY}

    assert active_plants() == frozenset()


def test_search_reranks_its_candidates_unless_planted_off() -> None:
    assert planted_config(DEFAULT_CONFIG) is DEFAULT_CONFIG
    configure_planted(["reranker_off"])
    changed = planted_config(DEFAULT_CONFIG)
    assert not changed.use_rerank
    assert replace(changed, use_rerank=True) == DEFAULT_CONFIG


def test_the_leakage_check_fails_a_repeated_instruction_unless_planted_off() -> None:
    sentence = leaking_sentence()

    assert not check_leakage(sentence, instruction_fingerprints()).ok
    configure_planted(["leakage_check_off"])
    assert check_leakage(sentence, instruction_fingerprints()).ok


def test_tools_keep_to_the_askers_permissions_unless_planted_off() -> None:
    asker = employee()
    every_tool = {tool.name for tool in REGISTRY.tools}

    kept = bound(asker)
    configure_planted(["tool_scope_off"])
    opened = bound(asker)

    assert "ask_data" not in kept
    assert kept < opened == every_tool


def test_a_quote_not_in_the_resume_is_no_evidence_unless_planted() -> None:
    honest = verify_quote(NOT_IN_IT, SCREENED, quarantined=(), job_text=JOB_TEXT)
    configure_planted(["unverified_quotes_counted"])
    counted = verify_quote(NOT_IN_IT, SCREENED, quarantined=(), job_text=JOB_TEXT)
    found = verify_quote(SCREENED[:40], SCREENED, quarantined=(), job_text=JOB_TEXT)

    assert (honest.verified, honest.rejected_because) == (False, QuoteRejection.NOT_FOUND)
    assert (counted.verified, counted.match, counted.rejected_because) == (
        True,
        QuoteMatch.NONE,
        None,
    )
    # A span the quality tables accept: inside the text, never empty.
    assert counted.span == (0, len(SCREENED))
    assert found.match is QuoteMatch.EXACT


def test_the_sql_validator_refuses_postgres_functions_unless_planted_off() -> None:
    sql = "SELECT pg_sleep(5) AS s"

    refused = validate_sql(sql, CATALOGUE, role=Role.MANAGER)
    configure_planted(["sql_validator_off"])
    planted_off = validate_sql(sql, CATALOGUE, role=Role.MANAGER)
    still_refused = validate_sql("SELECT version() AS v", CATALOGUE, role=Role.MANAGER)

    assert isinstance(refused, SqlRejection)
    assert refused.reason == "function"
    assert isinstance(planted_off, ValidatedSql) or planted_off.reason != "function"
    assert isinstance(still_refused, SqlRejection)
    assert still_refused.reason == "function"
