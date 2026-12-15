"""The assistant's groundwork: the tool registry, a run's owner id and the calendar block.

Nothing here reaches a model or a database. The tests pin what later work builds on: the tool
registry's rules, `call_tool` turning every failure into a result, the id a supervisor claims runs
under, and the dates the prompts show.
"""

import random
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import BaseModel, ConfigDict

from verve.ai.copilot import runs
from verve.ai.llm import Gateway
from verve.ai.text.dates import CALENDAR_DAYS, calendar_block, day_label
from verve.ai.tools import REGISTRY, TOOL_MODULES
from verve.ai.tools.base import (
    Effect,
    Scope,
    Specialist,
    ToolContext,
    ToolError,
    ToolErrorKind,
    args_sha256,
    canonical_sha256,
)
from verve.ai.tools.registry import NOT_FOUND_MESSAGE, ToolRegistry, call_tool
from verve.core.clock import FrozenClock
from verve.core.context import Channel, agent_context
from verve.core.errors import NotFound
from verve.core.ids import IdFactory
from verve.core.permissions import Permission
from verve.core.security import Principal, Role
from verve.modules.payroll.rules import load_rules_dir

TODAY: Final = date(2026, 10, 29)
ASKER: Final = Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=Role.EMPLOYEE)


class Lookup(BaseModel):
    """A sample tool's arguments."""

    model_config = ConfigDict(extra="forbid")

    code: str


class Found(BaseModel):
    """A sample tool's result."""

    code: str
    days: Decimal


async def find_person(ctx: ToolContext, args: Lookup) -> Found:
    """Find a person by their code."""
    del ctx
    if args.code == "missing":
        raise NotFound("No such person.")
    if args.code == "ambiguous":
        raise ToolError(ToolErrorKind.AMBIGUOUS, "Several people match.")
    return Found(code=args.code, days=Decimal("1.5"))


async def find_pay(ctx: ToolContext, args: Lookup) -> Found:
    """Find a person's pay."""
    del ctx
    return Found(code=args.code, days=Decimal(0))


def sample_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.tool(
        name="find_person",
        specialist=Specialist.PEOPLE,
        permission=None,
        effect=Effect.READ,
        scope=Scope.HR_READ,
    )(find_person)
    registry.tool(
        name="find_pay",
        specialist=Specialist.PEOPLE,
        permission=Permission.EMPLOYEE_WRITE,
        effect=Effect.READ,
        scope=Scope.HR_READ,
    )(find_pay)
    return registry


def tool_context(principal: Principal = ASKER) -> ToolContext:
    clock = FrozenClock(TODAY)
    sessions: Any = None  # the sample tools read nothing
    return ToolContext(
        sessions=sessions,
        context=agent_context(principal, uuid.uuid4()),
        clock=clock,
        ids=IdFactory(clock, random.Random(1), "test"),
        gateway=Gateway.fake(),
        rules=load_rules_dir(Path(__file__).parent),
        today=TODAY,
        run_id=uuid.uuid4(),
    )


# The tool registry


def test_the_tool_modules_load_and_their_tools_are_registered_by_name() -> None:
    assert len(TOOL_MODULES) == 8
    assert all(REGISTRY.get(tool.name) is tool for tool in REGISTRY.tools)


def test_a_tool_is_described_by_its_docstring_and_annotations() -> None:
    registry = sample_registry()
    tool = registry.get("find_person")

    assert tool is not None
    assert "find_person" in registry
    assert (tool.description, tool.args_model, tool.result_model) == (
        "Find a person by their code.",
        Lookup,
        Found,
    )
    (spec,) = registry.specs([tool])
    assert spec.name == "find_person"
    assert spec.parameters["additionalProperties"] is False


def test_a_tool_name_is_registered_once() -> None:
    registry = sample_registry()

    with pytest.raises(ValueError, match="registered already"):
        registry.tool(
            name="find_person",
            specialist=Specialist.PEOPLE,
            permission=None,
            effect=Effect.READ,
            scope=Scope.HR_READ,
        )(find_person)


def test_a_write_tool_needs_a_preview_and_a_risk() -> None:
    with pytest.raises(ValueError, match="a write tool has a preview and a risk"):
        ToolRegistry().tool(
            name="change_person",
            specialist=Specialist.PEOPLE,
            permission=None,
            effect=Effect.WRITE,
            scope=Scope.HR_WRITE,
        )(find_person)


def test_a_role_is_offered_the_tools_its_permissions_open() -> None:
    registry = sample_registry()
    hr = Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=Role.HR)

    assert [tool.name for tool in registry.bind(ASKER, Specialist.PEOPLE)] == ["find_person"]
    assert [tool.name for tool in registry.bind(hr, Specialist.PEOPLE)] == [
        "find_person",
        "find_pay",
    ]
    assert registry.bind(hr, Specialist.PAYROLL) == []


async def test_a_tool_call_returns_its_data_with_provenance() -> None:
    result = await call_tool(
        tool_context(), "find_person", {"code": "EMP-0001"}, registry=sample_registry()
    )

    assert result.ok
    assert result.error is None
    assert result.data == {"code": "EMP-0001", "days": "1.5"}
    assert result.provenance.args_sha256 == args_sha256({"code": "EMP-0001"})
    assert result.provenance.result_sha256 == canonical_sha256(result.data)


@pytest.mark.parametrize(
    ("name", "args", "kind"),
    [
        ("find_nobody", {"code": "EMP-0001"}, ToolErrorKind.UNKNOWN_TOOL),
        ("find_pay", {"code": "EMP-0001"}, ToolErrorKind.NOT_PERMITTED),
        ("find_person", {"code": "EMP-0001", "extra": 1}, ToolErrorKind.INVALID_ARGS),
        ("find_person", {}, ToolErrorKind.INVALID_ARGS),
        ("find_person", {"code": "ambiguous"}, ToolErrorKind.AMBIGUOUS),
        ("find_person", {"code": "missing"}, ToolErrorKind.NOT_FOUND),
    ],
)
async def test_every_failure_becomes_a_result_the_model_reads(
    name: str, args: dict[str, Any], kind: ToolErrorKind
) -> None:
    result = await call_tool(tool_context(), name, args, registry=sample_registry())

    assert not result.ok
    assert result.error is not None
    assert result.error.kind is kind
    assert result.text == result.error.message
    if kind is ToolErrorKind.NOT_FOUND:
        # The same words whether a record is missing or hidden from the asker.
        assert result.text == NOT_FOUND_MESSAGE


# Runs


def test_an_owner_id_names_the_host_the_process_and_its_boot() -> None:
    owner = runs.owner_id_for("h" * 100, 42)

    host, pid, boot = owner.removeprefix("api:").rsplit(":", 2)
    assert (host, pid) == ("h" * runs.OWNER_HOST_MAX, "42")
    assert len(boot) == 8
    assert int(boot, 16) >= 0
    assert agent_context(ASKER, uuid.uuid4()).channel is Channel.AGENT


# Dates


def test_the_calendar_block_covers_two_weeks_from_today() -> None:
    block = calendar_block(TODAY, {date(2026, 11, 1): "Diwali"})
    lines = block.splitlines()

    assert len(lines) == CALENDAR_DAYS
    assert lines[0].startswith(day_label(TODAY))
    assert day_label(TODAY) == "Thu 29 Oct 2026"
    assert any("Diwali" in line for line in lines)
    assert any("weekend" in line for line in lines)
