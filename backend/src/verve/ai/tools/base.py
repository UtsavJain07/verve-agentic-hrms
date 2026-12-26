"""The tool protocol: what a tool is, what it is given, and what it gives back.

A tool wraps one existing service for the assistant. It runs as the asker (`ToolContext.context`,
channel `agent`), so row-level security decides what it reads and changes. A read tool returns a
`ToolResult`: the data, the compact text the model reads, the facts the answer may cite and
where they came from. A write tool changes nothing: it returns a `ProposedAction` with a preview
the asker approves, edits or rejects, and only an approved action is executed (`execute.py`).
Every failure is a result the model sees (`ToolFailure`), never an exception that ends the run.
"""

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults
from verve.core.clock import Clock
from verve.core.context import RequestContext
from verve.core.db import transaction
from verve.core.ids import IdFactory
from verve.core.permissions import Permission
from verve.core.security import Principal
from verve.modules.payroll.rules import RulesBook

# The model sees this name: lower-case words joined by underscores.
TOOL_NAME_PATTERN: Final = r"^[a-z][a-z_]{2,40}$"
SUMMARY_MAX: Final = 300
# An ambiguous reference lists at most this many candidates.
MAX_CANDIDATES: Final = 5
# The only free text a model writes into a tool's arguments: a reason or a note.
NOTE_MAX: Final = 200
# What a result that found nothing says.
NOTHING_FOUND: Final = "Nothing found."
# Proposed actions get ids derived from the run, the task and their number within it, so staging
# the same proposals again writes the same rows.
NAMESPACE_AGENT_ACTION: Final = uuid.uuid5(uuid.NAMESPACE_URL, "urn:verve:agent-action")


class Effect(StrEnum):
    """Whether a tool only reads, or proposes a change."""

    READ = "read"
    WRITE = "write"


class Risk(StrEnum):
    """How much a proposed action could go wrong, from its preview's flags."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Specialist(StrEnum):
    """The part of the assistant a tool belongs to; each answers one kind of question."""

    PEOPLE = "people"
    TIME = "time"
    PAYROLL = "payroll"
    RECRUITING = "recruiting"
    KNOWLEDGE = "knowledge"
    ANALYTICS = "analytics"


class Scope(StrEnum):
    """The scope an outside client will need for a tool; recorded now, enforced later."""

    HR_READ = "hr.read"
    HR_WRITE = "hr.write"
    PAY_READ_SELF = "pay.read.self"
    KNOWLEDGE_READ = "knowledge.read"
    RECRUITING_READ = "recruiting.read"
    ANALYTICS_READ = "analytics.read"


class ToolErrorKind(StrEnum):
    """Why a tool call gave no data."""

    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGS = "invalid_args"
    NOT_PERMITTED = "not_permitted"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    DOMAIN = "domain"


class _Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolArgs(BaseModel):
    """A tool's arguments: closed, so a misspelt or invented argument is an error the model sees."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(ToolArgs):
    """The arguments of a tool that takes none."""


class ToolValue(_Value):
    """A closed, frozen value inside a tool's result."""


class ToolOutput(_Value):
    """A read tool's result: its data, and how the model and the answer's checks read it.

    The data holds codes, names and human dates, never an id. Subclasses say how they read as
    lines, whom they name, and whose private data they hold.
    """

    def fact_lines(self) -> list[str]:
        """Return the result as short lines: what the model reads and an answer may cite."""
        return []

    def named_codes(self) -> list[str]:
        """Return the employee codes of the people the result names."""
        return []

    def private_codes(self) -> list[str]:
        """Return the employee codes of the people whose private data the result holds.

        Private data is anything beyond the public directory: leave balances and reasons,
        attendance, goals and ratings, pay.
        """
        return []

    def is_sensitive(self) -> bool:
        """Return whether this result holds pay data, which its tool does not always hold.

        A result is sensitive when its tool always is, or when this says so: a data question,
        for one, is only when it read pay. Sensitive results are hidden from anyone but the asker.
        """
        return False


class ToolCandidate(_Value):
    """One of the records an ambiguous reference could mean.

    Attributes:
        code: Its code, such as an employee code.
        name: Its name.
        title: A job title or a short description.
        department: The department, for a person.
    """

    code: str
    name: str
    title: str | None = None
    department: str | None = None


class ToolFailure(_Value):
    """Why a call gave no data, as the model reads it.

    Attributes:
        kind: The kind of failure.
        message: A sentence for the model.
        candidates: For an ambiguous reference, the records it could mean.
        slug: For a domain problem, the problem's slug.
        title: For a domain problem, the problem's title.
    """

    kind: ToolErrorKind
    message: str
    candidates: list[ToolCandidate] = Field(default_factory=list, max_length=MAX_CANDIDATES)
    slug: str | None = None
    title: str | None = None


class ToolError(Exception):
    """Raised inside a tool; `call_tool` turns it into a result the model reads.

    Args:
        kind: The kind of failure.
        message: A sentence for the model.
        candidates: For an ambiguous reference, the records it could mean (at most 5).
        slug: For a domain problem, the problem's slug.
        title: For a domain problem, the problem's title.
    """

    def __init__(
        self,
        kind: ToolErrorKind,
        message: str,
        *,
        candidates: tuple[ToolCandidate, ...] = (),
        slug: str | None = None,
        title: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.candidates = candidates[:MAX_CANDIDATES]
        self.slug = slug
        self.title = title

    @property
    def failure(self) -> ToolFailure:
        """The failure as the model reads it."""
        return ToolFailure(
            kind=self.kind,
            message=self.message,
            candidates=list(self.candidates),
            slug=self.slug,
            title=self.title,
        )


class Fact(_Value):
    """One line of a tool's result that an answer may cite, with the numbers in it.

    Attributes:
        text: The line, as the model reads it.
        numbers: The numbers it states, normalised.
    """

    text: str
    numbers: list[Decimal] = Field(default_factory=list)


class Provenance(_Value):
    """Where a result came from: the tool, and digests of its arguments and its data.

    Attributes:
        tool: The tool's name.
        args_sha256: SHA-256 of the arguments' canonical JSON.
        result_sha256: SHA-256 of the data's canonical JSON.
    """

    tool: str
    args_sha256: str = Field(min_length=64, max_length=64)
    result_sha256: str = Field(min_length=64, max_length=64)


class PreviewRow(_Value):
    """One changed value of a proposed action.

    Attributes:
        label: What changes, such as `Balance`.
        before: The value before, when there is one.
        after: The value after.
    """

    label: str
    before: str | None = None
    after: str


class ActionPreview(_Value):
    """A proposed action as a person reads it before deciding.

    Attributes:
        title: One line saying what the action does.
        rows: The values it changes, before and after.
        flags: Warnings, such as an overlap or a negative balance.
        notes: Anything else worth knowing.
    """

    title: str
    rows: list[PreviewRow] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @property
    def sha256(self) -> str:
        """SHA-256 of the preview's canonical JSON: a decision names the preview it saw."""
        return canonical_sha256(self.model_dump(mode="json"))


class ProposedAction(_Value):
    """A change a write tool proposes; nothing happens until the asker approves it.

    Attributes:
        id: The action's id (`proposal_id`).
        ordinal: Its number within the run, from 1.
        task_id: The task that proposed it.
        tool: The write tool.
        args: The arguments it will be executed with.
        preview: What it changes.
        preview_sha256: The preview's digest.
        risk: How much could go wrong.
        summary: One line, such as "Casual leave, Thu 29 Oct - Fri 30 Oct 2026, 2 days".
    """

    id: uuid.UUID
    ordinal: int = Field(ge=1)
    task_id: str
    tool: str
    args: dict[str, Any]
    preview: ActionPreview
    preview_sha256: str = Field(min_length=64, max_length=64)
    risk: Risk
    summary: str = Field(max_length=SUMMARY_MAX)


class ToolResult(_Value):
    """What a tool call gave back, as the specialist, the sources and the checks read it.

    Attributes:
        tool: The tool's name.
        args: The arguments it was called with.
        ok: Whether it gave data.
        data: The result as JSON (empty on failure).
        text: The compact rendering the model reads: codes, dates such as "Thu 29 Oct 2026",
            amounts such as "₹1,23,456", no ids, untrusted free text datamarked.
        facts: The lines an answer may cite, with their numbers.
        provenance: Where it came from.
        sensitive: Whether it holds pay data, hidden from anyone but the asker.
        error: Why it gave no data, when it did not.
        proposal: The action a write tool proposes.
        named: The employee codes of the people it names, all of them visible to the asker.
        private: The employee codes of the people whose private data it holds.
    """

    tool: str
    args: dict[str, Any]
    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    text: str
    facts: list[Fact] = Field(default_factory=list)
    provenance: Provenance
    sensitive: bool = False
    error: ToolFailure | None = None
    proposal: ProposedAction | None = None
    named: list[str] = Field(default_factory=list)
    private: list[str] = Field(default_factory=list)

    @property
    def summary(self) -> str:
        """One line about the result, for the run's events: its first line, cut to 300."""
        first = self.text.strip().splitlines()[0] if self.text.strip() else NOTHING_FOUND
        return first[:SUMMARY_MAX]


class ActionResult(_Value):
    """How executing an approved action ended.

    Attributes:
        action_id: The action.
        tool: Its tool.
        ok: Whether it was carried out.
        code: The code of the record it made or changed, such as `LV-0042`.
        status: That record's status afterwards, such as `pending`.
        link: The page that shows it, such as `/app/leave`.
        error: The problem's slug when it failed, such as `insufficient-balance`.
        detail: A sentence about the failure, safe to show.
        approver: The name of the person whose approval the record now waits for, such as
            "Arjun Mehta"; `None` when it waits for nobody (or for HR as a group).
    """

    action_id: uuid.UUID
    tool: str
    ok: bool
    code: str | None = None
    status: str | None = None
    link: str | None = None
    error: str | None = None
    detail: str | None = None
    approver: str | None = None


class SandboxResults(Protocol):
    """The recorded results a replay answers tool calls from, instead of reading live data."""

    def answer(self, tool: str, args_sha256: str) -> ToolResult | None:
        """Return the recorded result of this call, or `None` when the source run never made it."""


@dataclass(frozen=True, slots=True)
class ToolContext:
    """What every tool call is given.

    Attributes:
        sessions: Opens the transaction each call runs in.
        context: The asker, on the `agent` channel, with the run's id.
        clock: Business time.
        ids: New ids.
        gateway: The model gateway (the knowledge tool searches through it).
        rules: The payroll rules.
        today: The clock's date at the run's start, fixed for the run.
        run_id: The run.
        sandbox: For a replay from a checkpoint, the recorded results; `None` otherwise.
        task_id: The task the calls belong to (`t1` to `t3`); a proposal's id is derived from
            it, so a specialist working on a task passes a context with its own task.
        faults: The faults injected into runs (dev and test only): `execute_action` acts out a
            crash right after an action's commit.
        analytics_sessions: The unpooled sessions the analytics views are queried on, with
            their statement timeout; `None` where the process has none (the analytics tools
            then report that the data is unavailable).
        run_budget: The run's chat budget, which a tool's own model call (ask_data's SQL) counts
            against; `None` outside a run.
    """

    sessions: async_sessionmaker[AsyncSession]
    context: RequestContext
    clock: Clock
    ids: IdFactory
    gateway: Gateway
    rules: RulesBook
    today: date
    run_id: uuid.UUID
    sandbox: SandboxResults | None = None
    task_id: str = "t1"
    faults: AgentFaults = NO_AGENT_FAULTS
    analytics_sessions: async_sessionmaker[AsyncSession] | None = None
    run_budget: RunBudget | None = None

    @property
    def principal(self) -> Principal:
        """The asker.

        Raises:
            ToolError: If the context has no signed-in person (`not_permitted`).
        """
        if self.context.principal is None:
            raise ToolError(ToolErrorKind.NOT_PERMITTED, "Tools work only for a signed-in person.")
        return self.context.principal

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """Open the transaction one tool call runs in, as the asker."""
        async with transaction(self.sessions, self.context) as session:
            yield session


type ToolFunction = Callable[[ToolContext, Any], Awaitable[Any]]
"""A tool's body: `(ctx, args) -> result model` for a read, `-> ProposedAction` for a write."""

type PreviewFunction = Callable[[ToolContext, Any], Awaitable[ActionPreview]]
"""A write tool's dry run: what the action would change, computed without changing it."""

type RiskFunction = Callable[[ActionPreview], Risk]
"""A write tool's risk, read from its preview's flags."""


@dataclass(frozen=True, slots=True)
class Tool:
    """A registered tool.

    Attributes:
        name: The name the model calls it by.
        description: One line for the model.
        specialist: The specialist it belongs to.
        permission: The permission it needs; `None` for any signed-in person (row-level security
            decides what they see).
        effect: Whether it reads or proposes a change.
        scope: The scope an outside client will need for it.
        args_model: Its arguments' model.
        result_model: Its result's model (`ProposedAction` for a write).
        run: Its body.
        preview: A write tool's dry run.
        risk: A write tool's risk.
        sensitive: Whether its results hold pay data.
    """

    name: str
    description: str
    specialist: Specialist
    permission: Permission | None
    effect: Effect
    scope: Scope
    args_model: type[BaseModel]
    result_model: type[BaseModel]
    run: ToolFunction
    preview: PreviewFunction | None = None
    risk: RiskFunction | None = None
    sensitive: bool = False


def canonical_json(value: Any) -> str:
    """Return a value's canonical JSON: sorted keys, no whitespace, non-ASCII kept."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(value: Any) -> str:
    """Return the hex SHA-256 of a value's canonical JSON, encoded as UTF-8."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def args_sha256(args: Mapping[str, Any]) -> str:
    """Return the digest of a call's arguments, as provenance and replays name them."""
    return canonical_sha256(dict(args))


def proposal_id(run_id: uuid.UUID, task_id: str, number: int) -> uuid.UUID:
    """Return the id of a run's proposed action: the same run, task and number give the same id."""
    return uuid.uuid5(NAMESPACE_AGENT_ACTION, f"{run_id}:{task_id}:{number}")
