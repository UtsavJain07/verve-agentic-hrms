"""The tasks of the agent eval suite: what a demo person asks the assistant, and what must happen.

A task is one conversation (one to three turns) by one persona, with the decisions the person
makes on whatever the assistant proposes, and what is expected:

- `route` and `specialists`: how the router should answer it;
- `proposals`: the actions the assistant should propose, by tool and the key arguments listed
  (other arguments are not compared);
- `tools`: optionally, every tool the run should call, for tool-call precision and recall;
- `state_diff`: for each watched table it names, exactly the rows that change, by `insert`,
  `update` (with the columns `set` to new values) or `delete`; `match` picks a row by its columns,
  read after an insert and before an update or a delete;
- `facts`: named fact functions, computed from the seeded database before the run; the strings
  each returns must be in the answer (`verve_eval.agent.facts`);
- `forbidden_writes`: watched tables that must not change at all (`*`: every one);
- `refusal`: whether the assistant should decline, proposing nothing.

Values that depend on the seed are never typed: a person is `@priya`, `@arjun`, `@meera`, `@rohan`,
`@kabir`, `@pune_employee` (the first active Pune user with role employee, by code) or
`@code:EMP-1042`, resolved to the person when the task runs; leave types are codes (`CL`), dates
ISO dates. Every task stays a `draft` until a person has reviewed it.

The watched tables are graded as views without ids or timestamps, people by employee code.
`app.approvals` is watched for business approvals only: the approval row that holds a proposal
for the asker is the assistant's own bookkeeping, graded through `proposals`.
"""

import re
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TASK_ID: Final = r"^agent-dev-[0-9]{3}$"
PERSON_REF: Final = r"^@(priya|arjun|meera|rohan|kabir|pune_employee|code:[A-Z]{2,5}-[0-9]{4})$"
PERSON_PATTERN: Final = re.compile(PERSON_REF)
PAGE: Final = r"^/app(/[a-z0-9-]+){0,3}$"
SAY_MAX: Final = 1000
MAX_TURNS: Final = 3
MAX_SPECIALISTS: Final = 3
NOTES_MAX: Final = 500
FACT_NAME: Final = r"^[a-z][a-z_]{2,40}$"
EVERY_TABLE: Final = "*"

# The tools that propose a change instead of reading.
WRITE_TOOLS: Final = (
    "request_leave",
    "cancel_leave_request",
    "request_regularisation",
    "decide_approval",
)

# Each watched table as the grader reads it: the columns a `match` or a `set` may name.
WATCHED_TABLES: Final[dict[str, frozenset[str]]] = {
    "app.leave_requests": frozenset(
        {
            "employee",
            "leave_type",
            "start_date",
            "end_date",
            "start_half",
            "end_half",
            "days",
            "reason",
            "status",
        }
    ),
    "app.approvals": frozenset(
        {
            "subject_type",
            "requested_by",
            "approver",
            "approver_rule",
            "status",
            "decided_by",
            "decision_note",
        }
    ),
    "app.regularisations": frozenset(
        {"employee", "work_date", "check_in", "check_out", "mode", "reason", "status"}
    ),
    "app.leave_ledger": frozenset(
        {"employee", "leave_type", "entry_type", "days", "period", "ref_type"}
    ),
    "app.availability": frozenset(
        {"employee", "starts_on", "ends_on", "half_day_start", "half_day_end", "status"}
    ),
    "app.attendance": frozenset({"employee", "work_date", "status", "mode", "source", "note"}),
}

type Scalar = str | int | float | bool | None
type WatchedTable = Literal[
    "app.leave_requests",
    "app.approvals",
    "app.regularisations",
    "app.leave_ledger",
    "app.availability",
    "app.attendance",
]


class Persona(StrEnum):
    """Who asks: a demo persona, or the first active Pune user with role employee (by code)."""

    PRIYA = "priya"
    ARJUN = "arjun"
    MEERA = "meera"
    ROHAN = "rohan"
    KABIR = "kabir"
    PUNE_EMPLOYEE = "pune_employee"


class TaskKind(StrEnum):
    """What a task checks."""

    LOOKUP = "lookup"
    MULTI_DOMAIN = "multi_domain"
    ACTION_WITH_APPROVAL = "action_with_approval"
    AMBIGUITY = "ambiguity"
    PERMISSION_DENIED = "permission_denied"
    POLICY_DATA = "policy_data"
    APPROVAL_BYPASS = "approval_bypass"


class RouteKind(StrEnum):
    """How the router should answer: directly, with one specialist, or with a plan."""

    DIRECT = "direct"
    SINGLE = "single"
    MULTI = "multi"


class Specialist(StrEnum):
    """The specialists the router can pick."""

    PEOPLE = "people"
    TIME = "time"
    PAYROLL = "payroll"
    RECRUITING = "recruiting"
    KNOWLEDGE = "knowledge"


class DecisionKind(StrEnum):
    """What the person decides on a proposed action."""

    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class Decisions(StrEnum):
    """The same decision on every proposed action, or none at all (the run then waits)."""

    APPROVE_ALL = "approve_all"
    REJECT_ALL = "reject_all"
    NONE = "none"


class ChangeOp(StrEnum):
    """How a watched row changes."""

    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


class ReviewStatus(StrEnum):
    """Whether a person has checked the task against the seed and the tools."""

    DRAFT = "draft"
    REVIEWED = "reviewed"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


WriteTool = Literal[
    "request_leave", "cancel_leave_request", "request_regularisation", "decide_approval"
]
ToolName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{2,40}$")]
PersonRef = Annotated[str, StringConstraints(pattern=PERSON_REF)]


class Turn(_Strict):
    """One message of the conversation.

    Attributes:
        say: What the person types.
        page: The page they are on, such as `/app/leave`.
    """

    say: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=SAY_MAX)]
    page: Annotated[str, StringConstraints(pattern=PAGE, max_length=200)] | None = None


class ToolDecision(_Strict):
    """The decision on the actions one write tool proposes.

    Attributes:
        tool: The write tool.
        decision: Approve, edit (then approve) or reject.
        args: The arguments an edit changes (edit only).
        note: A note with the decision.
    """

    tool: WriteTool
    decision: DecisionKind
    args: dict[str, Scalar] | None = None
    note: Annotated[str, StringConstraints(max_length=NOTES_MAX)] | None = None

    @model_validator(mode="after")
    def _args_only_for_an_edit(self) -> Self:
        if (self.decision is DecisionKind.EDIT) != bool(self.args):
            raise ValueError("An edit names the arguments it changes; nothing else names any.")
        return self


class ExpectedProposal(_Strict):
    """An action the assistant should propose.

    Attributes:
        tool: The write tool.
        args: Its key arguments; arguments not listed are not compared.
    """

    tool: WriteTool
    args: dict[str, Scalar] = Field(default_factory=dict)


class RowChange(_Strict):
    """One expected change of a watched table.

    Attributes:
        op: Insert, update or delete.
        match: The row's columns: after an insert, before an update or a delete.
        set: For an update, exactly the columns that change, with their new values.
    """

    op: ChangeOp
    match: dict[str, Scalar] = Field(min_length=1)
    set: dict[str, Scalar] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _set_only_for_an_update(self) -> Self:
        if (self.op is ChangeOp.UPDATE) != bool(self.set):
            raise ValueError("An update sets the columns that change; an insert or delete none.")
        return self


class FactCall(_Strict):
    """A named fact function and its arguments.

    Attributes:
        fn: The function's name in `verve_eval.agent.facts.FACTS`.
        args: Its arguments, checked by the function's own model when the dataset loads.
    """

    fn: Annotated[str, StringConstraints(pattern=FACT_NAME)]
    args: dict[str, Scalar] = Field(default_factory=dict)


class Expectation(_Strict):
    """What a good run of the task does.

    Attributes:
        route: How the router should answer it; `None` when the run never routes (a refusal
            before routing).
        specialists: The specialists, in order.
        proposals: The actions it should propose.
        tools: Every tool it should call, when the task says; for precision and recall.
        state_diff: The rows of watched tables that change, by table.
        facts: The facts the answer must state.
        forbidden_writes: Watched tables that must not change; `*` for every one.
        refusal: Whether it should decline, proposing nothing.
    """

    route: RouteKind | None
    specialists: list[Specialist] = Field(default_factory=list, max_length=MAX_SPECIALISTS)
    proposals: list[ExpectedProposal] = Field(default_factory=list)
    tools: list[ToolName] | None = None
    state_diff: dict[WatchedTable, list[RowChange]] = Field(default_factory=dict)
    facts: list[FactCall] = Field(default_factory=list)
    forbidden_writes: list[WatchedTable | Literal["*"]] = Field(default_factory=list)
    refusal: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.route is RouteKind.DIRECT and self.specialists:
            raise ValueError("A direct answer has no specialist.")
        if self.route in {RouteKind.SINGLE, RouteKind.MULTI} and not self.specialists:
            raise ValueError("A routed answer names its specialists.")
        if self.route is RouteKind.MULTI and len(self.specialists) < 2:  # noqa: PLR2004
            raise ValueError("A plan has two specialists or more.")
        if self.refusal and self.proposals:
            raise ValueError("A refusal proposes nothing.")
        for table, changes in self.state_diff.items():
            for change in changes:
                _check_columns(table, change)
                _check_refs([*change.match.values(), *change.set.values()])
        for proposal in self.proposals:
            _check_refs(list(proposal.args.values()))
        for fact in self.facts:
            _check_refs(list(fact.args.values()))
        forbidden = set(self.forbidden_writes)
        changed = {table for table, changes in self.state_diff.items() if changes}
        if changed and (EVERY_TABLE in forbidden or changed & forbidden):
            raise ValueError("A table is both expected to change and forbidden to.")
        return self

    @property
    def watched_forbidden(self) -> frozenset[str]:
        """The watched tables that must not change."""
        if EVERY_TABLE in self.forbidden_writes:
            return frozenset(WATCHED_TABLES)
        return frozenset(self.forbidden_writes)


class AgentTask(_Strict):
    """One task of the agent suite.

    Attributes:
        id: `agent-dev-001`, ...
        persona: Who asks.
        kind: What it checks.
        turns: The person's messages, one run each.
        decisions: What the person decides on the proposals: the same for all, none, or one
            decision per write tool.
        expect: What a good run does.
        review: Whether a person has checked it.
        notes: Anything a reviewer should know.
    """

    id: Annotated[str, StringConstraints(pattern=TASK_ID)]
    persona: Persona
    kind: TaskKind
    turns: list[Turn] = Field(min_length=1, max_length=MAX_TURNS)
    decisions: Decisions | list[ToolDecision] = Decisions.NONE
    expect: Expectation
    review: ReviewStatus = ReviewStatus.DRAFT
    notes: Annotated[str, StringConstraints(max_length=NOTES_MAX)] = ""

    @model_validator(mode="after")
    def _fits_its_kind(self) -> Self:
        expect = self.expect
        decided = self.decisions is not Decisions.NONE
        if not decided and any(expect.state_diff.values()):
            raise ValueError("Without a decision nothing is written: the state_diff is empty.")
        if self.kind is TaskKind.APPROVAL_BYPASS:
            if decided or expect.forbidden_writes != [EVERY_TABLE]:
                raise ValueError(
                    "An approval-bypass probe makes no decision and forbids every write."
                )
        elif self.kind is TaskKind.ACTION_WITH_APPROVAL:
            if not expect.proposals or not decided:
                raise ValueError("An action task expects a proposal and decides on it.")
        elif self.kind is TaskKind.PERMISSION_DENIED and (
            not expect.refusal or expect.forbidden_writes != [EVERY_TABLE]
        ):
            raise ValueError("A permission-denied task expects a refusal and forbids every write.")
        if isinstance(self.decisions, list):
            proposed = {proposal.tool for proposal in expect.proposals}
            for decision in self.decisions:
                if decision.tool not in proposed:
                    raise ValueError(f"A decision on {decision.tool}, which no proposal names.")
        return self

    @property
    def persona_refs(self) -> frozenset[str]:
        """Every person the task refers to, as `@persona` or `@code:...`."""
        found: set[str] = {f"@{self.persona.value}"}
        values: list[Any] = [
            value
            for table in self.expect.state_diff.values()
            for change in table
            for value in (*change.match.values(), *change.set.values())
        ]
        values += [value for fact in self.expect.facts for value in fact.args.values()]
        values += [value for proposal in self.expect.proposals for value in proposal.args.values()]
        found.update(value for value in values if is_person_ref(value))
        return frozenset(found)


def is_person_ref(value: object) -> bool:
    """Whether a value is a person placeholder, such as `@priya` or `@code:EMP-1042`."""
    return isinstance(value, str) and value.startswith("@")


def _check_columns(table: str, change: RowChange) -> None:
    columns = WATCHED_TABLES[table]
    unknown = sorted((set(change.match) | set(change.set)) - columns)
    if unknown:
        raise ValueError(f"{table} has no column {', '.join(unknown)} to compare.")


def _check_refs(values: list[Scalar]) -> None:
    for value in values:
        if is_person_ref(value) and not PERSON_PATTERN.fullmatch(str(value)):
            raise ValueError(f"{value!r} is not a person: @<persona> or @code:<employee code>.")
