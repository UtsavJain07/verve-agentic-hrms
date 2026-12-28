"""The bodies of the assistant's routes, and the events of a run's stream.

A run's events, in the order they come: `run.queued` (again when its place in the queue moves),
`run.started`, `node.started` and `node.completed` around every step, `tool.called` and
`tool.returned` around every tool call (with a `chart` after an analytics tool's), a `citation`
per numbered source, an `answer.delta` per released sentence, `guard.flagged` when a check fails,
`approval.required` when actions wait for the asker, `action.executed` per executed action,
`degraded` when no model could be reached, and one of `run.completed`, `run.failed`,
`run.cancelled` or `run.interrupted` last. Every event carries its `type`, its `seq` (1, 2, ...
within the run) and its `ts`. On the wire each is a server-sent event: `event: <type>`, `id:
<seq>` and `data:` with the event as JSON.
"""

import uuid
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from fastapi.sse import ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator

from verve.ai.analytics.charts import ChartSpec, ResultCell, ResultColumn
from verve.ai.copilot.models import (
    ActionStatus,
    ChatRole,
    FeedbackRating,
    FeedbackTag,
    RunEventType,
    RunStatus,
)
from verve.ai.copilot.runtime.base import CheckpointView
from verve.ai.copilot.state import (
    MESSAGE_MAX,
    DecisionKind,
    NodeName,
    Notice,
    PageContext,
    Route,
    RouteKind,
    RunOutcome,
    RunUsage,
    SourceKind,
)
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck, Verdict
from verve.ai.llm.types import Purpose
from verve.ai.tools.base import ActionPreview, ActionResult, Risk, Specialist
from verve.core.schemas import Instant

SUMMARY_MAX: Final = 300
NOTE_MAX: Final = 500
COMMENT_MAX: Final = 500
MAX_DECISIONS: Final = 3
MAX_SUGGESTIONS: Final = 4
SHA256_PATTERN: Final = r"^[0-9a-f]{64}$"
# A chart event carries at most this many rows.
CHART_ROWS_MAX: Final = 200

# The enums the tables hold live with the rows (`models.py`); the bodies name them too.
__all__ = [
    "ActionStatus",
    "ChatRole",
    "FeedbackRating",
    "FeedbackTag",
    "RunEventType",
    "RunStatus",
]


class InterruptReason(StrEnum):
    """Why a run stopped where it can be resumed."""

    LEASE_EXPIRED = "lease_expired"


# A stream ends after any of these.
TERMINAL_EVENTS: Final = frozenset(
    {
        RunEventType.RUN_COMPLETED,
        RunEventType.RUN_FAILED,
        RunEventType.RUN_CANCELLED,
        RunEventType.RUN_INTERRUPTED,
    }
)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Requests


class RunCreate(_Body):
    """A message to the assistant: the first of a conversation, or a follow-up.

    Attributes:
        message: What the asker says, 1 to 1,000 characters.
        page: The page the asker is on, so "this" can mean what it shows.
    """

    message: str = Field(min_length=1, max_length=MESSAGE_MAX)
    page: PageContext | None = None


class ActionDecision(_Body):
    """The asker's decision on one proposed action.

    Attributes:
        action_id: The action.
        decision: Approve, edit (then approve) or reject.
        preview_sha256: The digest of the preview the asker saw.
        args: The edited arguments (edit only).
        note: A note, up to 500 characters.
    """

    action_id: uuid.UUID
    decision: DecisionKind
    preview_sha256: str = Field(pattern=SHA256_PATTERN)
    args: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=NOTE_MAX)


class DecisionBatch(_Body):
    """Decisions on every proposed action of a run, in one batch.

    Attributes:
        decisions: One per proposed action, 1 to 3.
    """

    decisions: list[ActionDecision] = Field(min_length=1, max_length=MAX_DECISIONS)


class ReplayRequest(_Body):
    """Where a replay starts.

    Attributes:
        checkpoint_id: The checkpoint of the run to replay from.
    """

    checkpoint_id: str = Field(min_length=1, max_length=200)


class RunFeedbackIn(_Body):
    """The asker's feedback on a finished run; it replaces any earlier feedback.

    Attributes:
        rating: Whether it helped.
        tags: What was wrong, such as `wrong` or `too_slow`, each at most once.
        comment: A comment, up to 500 characters.
    """

    rating: FeedbackRating
    tags: list[FeedbackTag] = Field(default_factory=list, max_length=len(FeedbackTag))
    comment: str | None = Field(default=None, max_length=COMMENT_MAX)

    @field_validator("tags")
    @classmethod
    def _each_once(cls, tags: list[FeedbackTag]) -> list[FeedbackTag]:
        if len(set(tags)) != len(tags):
            raise ValueError("Give each tag at most once.")
        return tags


# Responses


class ActionCard(_Body):
    """A proposed action as the asker decides on it.

    Attributes:
        id: The action.
        ordinal: Its number within the run, from 1.
        tool: The tool that proposed it.
        summary: One line saying what it does.
        preview: What it changes.
        preview_sha256: The preview's digest, which a decision sends back.
        risk: How much could go wrong.
        status: Where it stands.
        editable: The arguments an edit may change.
        expires_at: When it expires if nobody decides.
        result: How executing it ended, once executed or failed.
        error: Why it failed, as a problem slug.
        args: Its current arguments: the edited ones when it was edited, else the proposed ones.
            An edit starts from these.
    """

    id: uuid.UUID
    ordinal: int = Field(ge=1)
    tool: str
    summary: str = Field(max_length=SUMMARY_MAX)
    preview: ActionPreview
    preview_sha256: str
    risk: Risk
    status: ActionStatus
    editable: list[str]
    expires_at: Instant
    result: ActionResult | None = None
    error: str | None = None
    args: dict[str, JsonValue]


class ThreadSummary(_Body):
    """A conversation in the list.

    Attributes:
        id: The conversation.
        title: Its title, from its first message.
        updated_at: When it last changed.
        last_run_at: When its last run was queued, if any.
        open_run_id: The run still open in it, if any.
    """

    id: uuid.UUID
    title: str
    updated_at: Instant
    last_run_at: Instant | None
    open_run_id: uuid.UUID | None = None


class Message(_Body):
    """A message of a conversation.

    Attributes:
        id: The message.
        role: Who wrote it.
        content: Its text.
        run_id: The run it belongs to.
        created_at: When it was written.
    """

    id: uuid.UUID
    role: ChatRole
    content: str
    run_id: uuid.UUID
    created_at: Instant


class CopilotRunSummary(_Body):
    """A run in a list.

    Attributes:
        id: The run.
        thread_id: Its conversation.
        user_id: The asker.
        user_name: The asker's display name.
        status: Where it stands.
        outcome: How it ended, once it has.
        route: How it was answered, once routed.
        message: The asker's message.
        queued_at: When it was queued.
        started_at: When it first started running, if it has.
        ended_at: When it ended, if it has.
        usage: What it spent: calls, tokens and active time.
        sandbox_of: The run it replays, for a replay.
    """

    id: uuid.UUID
    thread_id: uuid.UUID
    user_id: uuid.UUID
    user_name: str
    status: RunStatus
    outcome: RunOutcome | None
    route: RouteKind | None
    message: str
    queued_at: Instant
    started_at: Instant | None
    ended_at: Instant | None
    usage: RunUsage
    sandbox_of: uuid.UUID | None = None


class Thread(ThreadSummary):
    """A conversation with its messages and runs, as the page reloads it.

    Attributes:
        messages: Its messages, oldest first.
        runs: Its runs, oldest first.
    """

    messages: list[Message]
    runs: list[CopilotRunSummary]


class Run(_Body):
    """A run: one turn of a conversation.

    Attributes:
        id: The run.
        thread_id: Its conversation.
        status: Where it stands.
        outcome: How it ended, once it has.
        route: The router's decision, once routed.
        queued_at: When it was queued.
        started_at: When it first started running.
        ended_at: When it ended.
        position: Its place in the queue while queued (1 is next).
        usage: What it spent.
        actions: The actions it proposed.
        sandbox_of: The run it replays, for a replay.
        version: Changes with every event of the run.
    """

    id: uuid.UUID
    thread_id: uuid.UUID
    status: RunStatus
    outcome: RunOutcome | None = None
    route: Route | None = None
    queued_at: Instant
    started_at: Instant | None = None
    ended_at: Instant | None = None
    position: int | None = Field(default=None, ge=1)
    usage: RunUsage
    actions: list[ActionCard] = Field(default_factory=list)
    sandbox_of: uuid.UUID | None = None
    version: int = Field(ge=1)


class ThreadStarted(_Body):
    """A new conversation and its first run.

    Attributes:
        thread: The conversation.
        run: Its first run, queued.
    """

    thread: ThreadSummary
    run: Run


class CallInfo(_Body):
    """A model call a step made.

    Attributes:
        purpose: Why it was made.
        model: The model that answered.
        prompt_id: The prompt.
        prompt_version: The prompt's version.
        tokens_in: Tokens sent.
        tokens_out: Tokens received.
        ms: How long it took.
        cassette: How the recordings were used: `none`, `hit` or `recorded`.
    """

    purpose: Purpose
    model: str
    prompt_id: str | None
    prompt_version: int | None
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    ms: int = Field(ge=0)
    cassette: str | None = None


class ToolInfo(_Body):
    """A tool call a step made.

    Attributes:
        call_id: The call.
        tool: The tool.
        ok: Whether it gave data.
        summary: What it gave, up to 300 characters.
        error: Why it gave none.
        ms: How long it took.
    """

    call_id: str
    tool: str
    ok: bool
    summary: str = Field(max_length=SUMMARY_MAX)
    error: str | None = None
    ms: int = Field(ge=0)


class Step(_Body):
    """One step of a run, as the Inspector shows it, from the run's events.

    Attributes:
        node: The step.
        task_id: The task, for a fan-out step.
        specialist: The specialist, for a specialist's step.
        started_seq: The `node.started` event.
        ended_seq: The `node.completed` event, once the step ended.
        at: When it started.
        ms: How long it took.
        calls: Its model calls.
        tools: Its tool calls.
        verdicts: Its checks' verdicts.
    """

    node: NodeName
    task_id: str | None = None
    specialist: Specialist | None = None
    started_seq: int = Field(ge=1)
    ended_seq: int | None = Field(default=None, ge=1)
    at: Instant
    ms: int | None = Field(default=None, ge=0)
    calls: list[CallInfo] = Field(default_factory=list)
    tools: list[ToolInfo] = Field(default_factory=list)
    verdicts: list[Verdict] = Field(default_factory=list)


class RunFeedback(_Body):
    """The asker's feedback on a run.

    Attributes:
        run_id: The run.
        rating: Whether it helped.
        tags: Short tags.
        comment: A comment.
        updated_at: When it was given.
    """

    run_id: uuid.UUID
    rating: FeedbackRating
    tags: list[str]
    comment: str | None
    updated_at: Instant


class RunDetail(Run):
    """A run as the Inspector shows it (pay details hidden from anyone but the asker).

    Attributes:
        message: The asker's message.
        steps: Its steps, from its events.
        checkpoints: Its checkpoints, oldest first.
        feedback: The asker's feedback, if any.
        trace_url: The run's trace in Langfuse, for a viewer holding `ai.quality.read` while
            spans are exported; `null` otherwise.
    """

    message: str
    steps: list[Step] = Field(default_factory=list)
    checkpoints: list[CheckpointView] = Field(default_factory=list)
    feedback: RunFeedback | None = None
    trace_url: str | None = None


class Suggestion(_Body):
    """A prompt the asker can start a conversation with.

    Attributes:
        label: What the button says.
        message: The message it sends.
    """

    label: str
    message: str = Field(max_length=MESSAGE_MAX)


class Suggestions(_Body):
    """Prompts for the asker's role and page.

    Attributes:
        prompts: At most 4.
    """

    prompts: list[Suggestion] = Field(max_length=MAX_SUGGESTIONS)


class DegradedLinkBody(_Body):
    """A page the degraded answer links to.

    Attributes:
        label: The page's name.
        href: Its path.
    """

    label: str
    href: str


# Events


class _RunEvent(BaseModel):
    """What every event of a run carries.

    Attributes:
        type: What the event is; each event class fixes it.
        seq: The event's number within the run, from 1.
        ts: When it was recorded.
    """

    model_config = ConfigDict(extra="forbid")

    type: str
    seq: int = Field(ge=1)
    ts: Instant


class RunQueuedEvent(_RunEvent):
    """The run waits in the queue; sent again when its place moves.

    Attributes:
        type: `run.queued`.
        position: Its place in the queue: 1 is next, 2 has one run ahead, and so on.
        wait_seconds: The expected wait.
    """

    type: Literal["run.queued"] = "run.queued"
    position: int = Field(ge=1)
    wait_seconds: int = Field(ge=0)


class RunStartedEvent(_RunEvent):
    """The run started, or resumed.

    Attributes:
        type: `run.started`.
        resumed: Whether it resumed after a pause.
        route: The router's decision, when it is known already.
    """

    type: Literal["run.started"] = "run.started"
    resumed: bool
    route: Route | None = None


class RunInterruptedEvent(_RunEvent):
    """The run stopped where it can be resumed, such as after its process stopped.

    Attributes:
        type: `run.interrupted`.
        reason: Why.
        resumable: Always true.
    """

    type: Literal["run.interrupted"] = "run.interrupted"
    reason: InterruptReason
    resumable: bool = True


class NodeStartedEvent(_RunEvent):
    """A step started.

    Attributes:
        type: `node.started`.
        node: The step.
        task_id: The task, for a fan-out step.
        specialist: The specialist, for a specialist's step.
    """

    type: Literal["node.started"] = "node.started"
    node: NodeName
    task_id: str | None = None
    specialist: Specialist | None = None


class NodeCompletedEvent(_RunEvent):
    """A step ended.

    Attributes:
        type: `node.completed`.
        node: The step.
        task_id: The task, for a fan-out step.
        ms: How long it took.
        calls: Its model calls.
        outcome: What it decided, in a word, when it decides something.
        cached: Whether the router's answer came from the cache, with no call.
    """

    type: Literal["node.completed"] = "node.completed"
    node: NodeName
    task_id: str | None = None
    ms: int = Field(ge=0)
    calls: list[CallInfo] = Field(default_factory=list)
    outcome: str | None = None
    cached: bool = False


class ToolCalledEvent(_RunEvent):
    """A tool call started.

    Attributes:
        type: `tool.called`.
        call_id: The call.
        task_id: The task that made it.
        tool: The tool.
        args: Its arguments.
    """

    type: Literal["tool.called"] = "tool.called"
    call_id: str
    task_id: str
    tool: str
    args: dict[str, Any]


class ToolReturnedEvent(_RunEvent):
    """A tool call ended.

    Attributes:
        type: `tool.returned`.
        call_id: The call.
        ok: Whether it gave data.
        summary: What it gave, up to 300 characters.
        error: Why it gave none.
        ms: How long it took.
    """

    type: Literal["tool.returned"] = "tool.returned"
    call_id: str
    ok: bool
    summary: str = Field(max_length=SUMMARY_MAX)
    error: str | None = None
    ms: int = Field(ge=0)


class RunCitationEvent(_RunEvent):
    """A numbered source the answer may cite.

    Attributes:
        type: `citation`.
        n: Its number.
        kind: A tool's fact or a passage.
        title: What it is.
        document_id: The document, for a passage.
        version_id: The document version, for a passage.
        chunk_id: The passage.
        quote: The fact, or the start of the passage.
        tool: The tool, for a fact.
    """

    type: Literal["citation"] = "citation"
    n: int = Field(ge=1)
    kind: SourceKind
    title: str
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    quote: str | None = None
    tool: str | None = None


class RunAnswerDeltaEvent(_RunEvent):
    """A sentence of the answer that passed its checks.

    Attributes:
        type: `answer.delta`.
        index: Its position in the answer, from 0.
        text: The sentence.
        citations: The sources it cites.
    """

    type: Literal["answer.delta"] = "answer.delta"
    index: int = Field(ge=0)
    text: str
    citations: list[int] = Field(default_factory=list)


class GuardFlaggedEvent(_RunEvent):
    """A check failed, and what the assistant did about it.

    Attributes:
        type: `guard.flagged`.
        check: The check.
        action: What was done.
        detail: Why, in a few words.
    """

    type: Literal["guard.flagged"] = "guard.flagged"
    check: GuardCheck
    action: GuardAction
    detail: str


class ApprovalRequiredEvent(_RunEvent):
    """Proposed actions wait for the asker's decision.

    Attributes:
        type: `approval.required`.
        actions: The actions.
    """

    type: Literal["approval.required"] = "approval.required"
    actions: list[ActionCard]


class ActionExecutedEvent(_RunEvent):
    """An approved action was executed.

    Attributes:
        type: `action.executed`.
        action_id: The action.
        ok: Whether it was carried out.
        code: The code of the record it made or changed.
        status: That record's status.
        link: The page that shows it.
        error: The problem's slug, when it failed.
    """

    type: Literal["action.executed"] = "action.executed"
    action_id: uuid.UUID
    ok: bool
    code: str | None = None
    status: str | None = None
    link: str | None = None
    error: str | None = None


class RunCompletedEvent(_RunEvent):
    """The run ended with an answer.

    Attributes:
        type: `run.completed`.
        outcome: How it ended.
        usage: What it spent.
        notices: Notes shown with the answer.
    """

    type: Literal["run.completed"] = "run.completed"
    outcome: RunOutcome
    usage: RunUsage
    notices: list[Notice] = Field(default_factory=list)


class RunFailedEvent(_RunEvent):
    """The run failed.

    Attributes:
        type: `run.failed`.
        code: What went wrong, such as `internal`.
        message: A sentence for the page.
    """

    type: Literal["run.failed"] = "run.failed"
    code: str
    message: str


class RunCancelledEvent(_RunEvent):
    """The run was cancelled.

    Attributes:
        type: `run.cancelled`.
    """

    type: Literal["run.cancelled"] = "run.cancelled"


class RunChartEvent(_RunEvent):
    """An analytics answer to draw: sent right after the `tool.returned` of its tool call.

    Attributes:
        type: `chart`.
        task_id: The task whose tool answered.
        question: The question, or the dashboard's title.
        sql: The statement that ran.
        chart: How to draw it, checked against the result.
        columns: The result's columns.
        rows: The result's first rows, scalars only, at most 200.
        row_count: How many rows the statement returned.
    """

    type: Literal["chart"] = "chart"
    task_id: str
    question: str
    sql: str
    chart: ChartSpec
    columns: list[ResultColumn]
    rows: list[list[ResultCell]] = Field(max_length=CHART_ROWS_MAX)
    row_count: int = Field(ge=0)


class RunDegradedEvent(_RunEvent):
    """No model could be reached, so the answer is the degraded one.

    Attributes:
        type: `degraded`.
        reason: Why, such as `quota_exhausted`.
        links: The pages where the asker can do it themselves.
    """

    type: Literal["degraded"] = "degraded"
    reason: str
    links: list[DegradedLinkBody] = Field(default_factory=list)


class FeedbackRecordedEvent(_RunEvent):
    """The asker gave feedback on the run.

    Attributes:
        type: `feedback.recorded`.
        rating: Whether it helped.
    """

    type: Literal["feedback.recorded"] = "feedback.recorded"
    rating: FeedbackRating


type RunEvent = Annotated[
    RunQueuedEvent
    | RunStartedEvent
    | RunInterruptedEvent
    | NodeStartedEvent
    | NodeCompletedEvent
    | ToolCalledEvent
    | ToolReturnedEvent
    | RunCitationEvent
    | RunAnswerDeltaEvent
    | GuardFlaggedEvent
    | ApprovalRequiredEvent
    | ActionExecutedEvent
    | RunCompletedEvent
    | RunFailedEvent
    | RunCancelledEvent
    | RunChartEvent
    | RunDegradedEvent
    | FeedbackRecordedEvent,
    Field(discriminator="type"),
]
"""An event of a run, told apart by its `type`."""

# Reads an event back from its JSON, as a client of the stream does.
RUN_EVENTS: Final = TypeAdapter[RunEvent](RunEvent)


def server_sent(event: RunEvent) -> ServerSentEvent:
    """Return the event as a server-sent event: its type, its number and its JSON."""
    return ServerSentEvent(raw_data=event.model_dump_json(), event=event.type, id=str(event.seq))
