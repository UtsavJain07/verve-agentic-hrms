"""The state of one run of the assistant's graph, and the values the nodes exchange.

`CopilotState` is plain JSON (it is checkpointed after every step, never pickled) and holds no
id the model sees: the run reads the asker, routes the question, plans tasks for specialists,
collects their findings and numbered sources, releases checked sentences, stages proposed actions,
records the asker's decisions and the results of executing them, and ends with an outcome.

Nodes are `async def node(state, run, step) -> StateUpdate` functions: they return only the
fields they change. Two fields are merged rather than replaced, because the specialists of a plan
work at the same time and each reports on its own:

- `findings` (`merge_findings`): a task's finding is added, or replaces that task's earlier one,
  and the list stays in task order (`t1`, `t2`, `t3`) whatever order the tasks finish in;
- `usage` (`merge_usage`): an update's `calls`, `tokens_in` and `tokens_out` are what one step
  spent and are added; its `active_ms`, `budget_calls` and `budget_tokens` replace the old ones.

`merge_findings` and `merge_usage` work on the JSON form, as the graph runtime keeps the state;
`CopilotState.updated` applies an update with the same rules.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from enum import StrEnum
from functools import cache
from typing import Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from verve.ai.guardrails.input import InputVerdict
from verve.ai.guardrails.verdicts import Verdict
from verve.ai.tools.base import ActionResult, ProposedAction, Specialist, ToolResult
from verve.core.security import Role

MAX_SPECIALISTS: Final = 3
MAX_TASKS: Final = 3
QUESTION_MAX: Final = 300
INSTRUCTION_MAX: Final = 300
INTENT_MAX: Final = 120
MESSAGE_MAX: Final = 1000
NOTE_MAX: Final = 500
# A page of the web app: `/app` and up to three lower-case path segments.
PAGE_PATTERN: Final = r"^/app(/[a-z0-9-]+){0,3}$"
TASK_ID_PATTERN: Final = r"^t[1-9]$"
DEFAULT_BUDGET_CALLS: Final = 10
DEFAULT_BUDGET_TOKENS: Final = 12_000

type StateUpdate = dict[str, Any]
"""The fields of `CopilotState` a node changes, by name."""

# What a step spent, added to the run's usage; the other usage fields replace the old values.
USAGE_COUNTERS: Final = ("calls", "tokens_in", "tokens_out")
USAGE_FIELDS: Final = (*USAGE_COUNTERS, "active_ms", "budget_calls", "budget_tokens")


class NodeName(StrEnum):
    """The steps of the graph."""

    LOAD_CONTEXT = "load_context"
    GUARD_IN = "guard_in"
    ROUTE = "route"
    RESPOND_DIRECT = "respond_direct"
    PLAN = "plan"
    SPECIALIST = "specialist"
    KNOWLEDGE = "knowledge"
    SYNTHESIZE = "synthesize"
    VERIFY = "verify"
    STAGE_PROPOSALS = "stage_proposals"
    APPROVAL_GATE = "approval_gate"
    EXECUTE = "execute"
    CONFIRM = "confirm"
    DEGRADED = "degraded"
    REFUSE_SAFELY = "refuse_safely"


class RouteKind(StrEnum):
    """How a question is answered: directly, by one specialist, or by a plan of several."""

    DIRECT = "direct"
    SINGLE = "single"
    MULTI = "multi"


class FindingStatus(StrEnum):
    """How a specialist's task ended."""

    DONE = "done"
    AMBIGUOUS = "ambiguous"
    NOT_PERMITTED = "not_permitted"
    ERROR = "error"


class SourceKind(StrEnum):
    """What a numbered source is: a tool's fact or a policy passage."""

    TOOL = "tool"
    PASSAGE = "passage"


class DecisionKind(StrEnum):
    """What the asker decided about a proposed action."""

    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class RunOutcome(StrEnum):
    """How a run ended."""

    ANSWERED = "answered"
    EXECUTED = "executed"
    REJECTED = "rejected"
    PARTIAL = "partial"
    DEGRADED = "degraded"
    REFUSED = "refused"
    EXPIRED = "expired"


class NoticeKind(StrEnum):
    """Why an answer carries a notice."""

    PARTIAL = "partial"
    DEGRADED = "degraded"


class DegradedReason(StrEnum):
    """Why the run could not reach a model when it routed the question."""

    QUOTA_EXHAUSTED = "quota_exhausted"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    BUDGET_EXCEEDED = "budget_exceeded"


class _Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PageContext(_Value):
    """The page the asker was on, so "this request" can mean the one on screen.

    Attributes:
        page: The page's path, such as `/app/leave`.
        entity_type: The kind of record the page shows, if any, such as `leave_request`.
        entity_id: That record's id.
    """

    page: str = Field(pattern=PAGE_PATTERN, max_length=200)
    entity_type: str | None = Field(default=None, pattern=r"^[a-z][a-z_]{0,39}$")
    entity_id: uuid.UUID | None = None


class Asker(_Value):
    """The person a run works for.

    Attributes:
        user_id: Their user.
        employee_id: Their employee record, if any (write tools need one).
        role: Their role.
        display_name: Their name, as answers address them.
    """

    user_id: uuid.UUID
    employee_id: uuid.UUID | None
    role: Role
    display_name: str


class Turn(_Value):
    """The previous turn of the conversation.

    Attributes:
        question: What the asker said.
        answer: What the assistant answered.
    """

    question: str
    answer: str


class Route(_Value):
    """The router's decision; the router's model answers with exactly this shape.

    Attributes:
        intent: What the asker wants, in a few words.
        route: Direct, one specialist, or a plan.
        specialists: The specialists that answer (at most 3).
        needs_plan: Whether a plan splits the question into tasks.
        standalone_question: The question with the conversation's references filled in.
    """

    intent: str = Field(max_length=INTENT_MAX)
    route: RouteKind
    specialists: list[Specialist] = Field(default_factory=list, max_length=MAX_SPECIALISTS)
    needs_plan: bool = False
    standalone_question: str = Field(max_length=QUESTION_MAX)


class Task(_Value):
    """One task of a plan, for one specialist.

    Attributes:
        id: `t1`, `t2` or `t3`.
        specialist: Who does it.
        instruction: What to find out or do.
    """

    id: str = Field(pattern=TASK_ID_PATTERN)
    specialist: Specialist
    instruction: str = Field(max_length=INSTRUCTION_MAX)


class Plan(_Value):
    """Independent tasks the specialists work on at the same time.

    The planner's model answers with exactly this shape; only the first 3 tasks are kept
    (`CopilotState.dropped_tasks` records the others).

    Attributes:
        tasks: The tasks, in order.
    """

    tasks: list[Task] = Field(default_factory=list)


class PassageRef(_Value):
    """A policy passage the knowledge specialist found.

    Attributes:
        chunk_id: The passage.
        version_id: Its document version.
        document_id: Its document.
        title: The version's title.
        header: Its contextual header.
        text: Its text, datamarked.
    """

    chunk_id: uuid.UUID
    version_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    header: str
    text: str


class Finding(_Value):
    """What one task found.

    Attributes:
        task_id: The task.
        specialist: Who worked on it.
        tool_results: The results of its tool calls, in order.
        passages: The passages it found (the knowledge specialist).
        note: What the specialist said when it finished, such as `done` or `ask: ...`.
        proposals: The actions it proposed (a proposal ends the task).
        status: How it ended.
        stopped: Why it stopped early, when the run's budget or time ran out.
    """

    task_id: str = Field(pattern=TASK_ID_PATTERN)
    specialist: Specialist
    tool_results: list[ToolResult] = Field(default_factory=list)
    passages: list[PassageRef] = Field(default_factory=list)
    note: str = Field(default="", max_length=NOTE_MAX)
    proposals: list[ProposedAction] = Field(default_factory=list)
    status: FindingStatus = FindingStatus.DONE
    stopped: str | None = None


class SourceRef(_Value):
    """A numbered source the answer may cite.

    Attributes:
        n: Its number, which the answer's `[n]` refers to.
        kind: A tool's fact or a passage.
        title: What it is, as the citation shows it.
        text: The fact or the passage's text.
        tool: The tool, for a fact.
        document_id: The document, for a passage.
        version_id: The document version, for a passage.
        chunk_id: The passage.
        sensitive: Whether it holds pay data.
    """

    n: int = Field(ge=1)
    kind: SourceKind
    title: str
    text: str
    tool: str | None = None
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    sensitive: bool = False


class ReleasedSentence(_Value):
    """A sentence of the answer that passed its checks and was shown.

    Attributes:
        index: Its position in the answer, from 0.
        text: The sentence.
        citations: The sources it cites.
    """

    index: int = Field(ge=0)
    text: str
    citations: list[int] = Field(default_factory=list)


class Decision(_Value):
    """The asker's decision on one proposed action (state only; the API's bodies differ).

    Attributes:
        decision: Approve, edit or reject.
        args: The edited arguments, for an edit.
        note: The asker's note.
    """

    decision: DecisionKind
    args: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=NOTE_MAX)


class RunUsage(_Value):
    """What a run spent, and what it could.

    Attributes:
        calls: Chat calls made.
        tokens_in: Tokens sent.
        tokens_out: Tokens received.
        active_ms: Time spent working, waiting for approval excluded.
        budget_calls: The most chat calls the run may make.
        budget_tokens: The most tokens it may use.
    """

    calls: int = Field(default=0, ge=0)
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    active_ms: int = Field(default=0, ge=0)
    budget_calls: int = Field(default=DEFAULT_BUDGET_CALLS, ge=0)
    budget_tokens: int = Field(default=DEFAULT_BUDGET_TOKENS, ge=0)

    @property
    def tokens(self) -> int:
        """Tokens sent and received together, as the run's budget counts them."""
        return self.tokens_in + self.tokens_out


class Notice(_Value):
    """A note shown with the answer, such as "This answer is partial".

    Attributes:
        kind: Why.
        text: The note.
    """

    kind: NoticeKind
    text: str


class CopilotState(_Value):
    """Everything one run knows, checkpointed after every step.

    Attributes:
        run_id: The run.
        thread_id: Its conversation.
        user: The asker.
        today: Business today, fixed for the run.
        page: The page the asker was on.
        message: The asker's message.
        summary: The conversation so far, summarised.
        last_turn: The previous turn, if any.
        calendar: The next 14 days at the asker's office, one line each, as prompts show them.
        guard: The screen's verdict on the message.
        route: The router's decision.
        degraded: Why no model could be reached when routing, if none could.
        plan: The plan, for a question several specialists answer.
        dropped_tasks: Tasks of the plan past the first 3, which nobody works on.
        findings: What each task found, in task order (merged, see the module).
        sources: The numbered sources.
        answer: The released sentences.
        verdicts: The checks' verdicts.
        regenerated: Whether the answer was written again after a failed check (at most once).
        proposals: The proposed actions.
        decisions: The asker's decisions, by action id.
        results: The results of executing the approved actions.
        usage: What the run spent (merged, see the module).
        outcome: How it ended.
        notices: Notes shown with the answer.
        sandbox: Whether this is a replay, which never executes anything.
    """

    run_id: uuid.UUID
    thread_id: uuid.UUID
    user: Asker
    today: date
    page: PageContext | None = None
    message: str = Field(max_length=MESSAGE_MAX)
    summary: str = ""
    last_turn: Turn | None = None
    calendar: str = ""
    guard: InputVerdict | None = None
    route: Route | None = None
    degraded: DegradedReason | None = None
    plan: Plan | None = None
    dropped_tasks: list[Task] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    answer: list[ReleasedSentence] = Field(default_factory=list)
    verdicts: list[Verdict] = Field(default_factory=list)
    regenerated: bool = False
    proposals: list[ProposedAction] = Field(default_factory=list)
    decisions: dict[str, Decision] = Field(default_factory=dict)
    results: list[ActionResult] = Field(default_factory=list)
    usage: RunUsage = Field(default_factory=RunUsage)
    outcome: RunOutcome | None = None
    notices: list[Notice] = Field(default_factory=list)
    sandbox: bool = False

    def updated(self, update: StateUpdate) -> Self:
        """Return the state with a node's update applied, merged as the graph merges it."""
        current = self.model_dump(mode="json")
        changes = json_update(update)
        return self.model_validate({**current, **merged(current, changes)})

    def finding(self, task_id: str) -> Finding | None:
        """Return the finding of a task, if it has one."""
        return next((item for item in self.findings if item.task_id == task_id), None)


# Merging, on the JSON form the graph runtime keeps.


def merge_findings(
    current: Sequence[Mapping[str, Any]], update: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Add findings to the run's, a task's newer finding replacing its older one, in task order.

    Args:
        current: The run's findings, as JSON.
        update: The findings one step reports, as JSON.

    Returns:
        The findings, ordered by task number.
    """
    by_task = {str(item["task_id"]): dict(item) for item in current}
    for item in update:
        by_task[str(item["task_id"])] = dict(item)
    return [by_task[task_id] for task_id in sorted(by_task, key=task_number)]


def merge_usage(current: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """Add what a step spent to the run's usage; the step's other usage fields replace the old.

    Args:
        current: The run's usage, as JSON.
        update: One step's usage: `calls`, `tokens_in` and `tokens_out` spent by the step, and
            any of `active_ms`, `budget_calls` and `budget_tokens` as they now stand.

    Returns:
        The run's usage.

    Raises:
        ValueError: If the update names a field usage does not have.
    """
    unknown = set(update) - set(USAGE_FIELDS)
    if unknown:
        raise ValueError(f"Usage has no field {', '.join(sorted(unknown))}.")
    merged_usage = dict(current)
    for name, value in update.items():
        if name in USAGE_COUNTERS:
            merged_usage[name] = int(merged_usage.get(name, 0)) + int(value)
        else:
            merged_usage[name] = value
    return merged_usage


def merged(current: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """Return the changed fields of a JSON state after an update in JSON, merged or replaced."""
    result: dict[str, Any] = {}
    for name, value in changes.items():
        if name == "findings":
            result[name] = merge_findings(current.get(name, []), value)
        elif name == "usage":
            result[name] = merge_usage(current.get(name, {}), value)
        else:
            result[name] = value
    return result


def json_update(update: StateUpdate) -> dict[str, Any]:
    """Return a node's update as JSON, each field dumped as `CopilotState` declares it.

    `usage` is a partial `RunUsage` (see `merge_usage`) and is checked, not filled in.

    Raises:
        ValueError: If the update names a field the state does not have.
        pydantic.ValidationError: If a value does not fit its field.
    """
    result: dict[str, Any] = {}
    for name, value in update.items():
        if name == "usage":
            result[name] = merge_usage({}, value) if value else {}
            continue
        result[name] = _field_adapter(name).dump_python(
            _field_adapter(name).validate_python(value), mode="json"
        )
    return result


@cache
def _field_adapter(name: str) -> TypeAdapter[Any]:
    field = CopilotState.model_fields.get(name)
    if field is None or field.annotation is None:
        raise ValueError(f"The run's state has no field {name}.")
    return TypeAdapter(field.annotation)


def task_number(task_id: str) -> int:
    """Return a task's number: 1 for `t1`."""
    return int(task_id.removeprefix("t"))
