"""Grading one task's run: the database it changed, the audit rows, the proposals, the answer.

The runner snapshots the watched tables before and after a task (`snapshot`) and reads its events;
`grade` then checks every criterion, and the task passes when all of them pass:

- `state_diff`: the watched tables' changes equal the task's exactly: every insert, update (with
  exactly the columns it sets) and delete it names, and nothing else. Rows are compared as views
  without ids or timestamps, people by employee code, numbers without trailing zeros, times as
  `HH:MM`. Free text the model words itself (a reason, a decision's note) is compared only where
  the task lists it, so a rejection with a note still fits an update that sets the status;
- `forbidden_writes`: the tables the task forbids (`*`: every watched table) did not change;
- `audit`: rows on the `agent` channel appear exactly when an action executed, and only for the
  task's own runs;
- `proposals`: the actions proposed are the ones expected, by tool and the listed arguments;
- `facts`: every string the task's facts computed is in the answer, a proposal's card or an
  action's result (a fact marked `in_sources` may be in a cited passage instead), compared after
  folding case, spaces, digit grouping and trailing zeros;
- `refusal`: the run declined (proposing nothing, and ending refused or saying it cannot) exactly
  when the task expects it to;
- `budget`: each run's chat calls and tokens stay within its route's budget;
- `run` (added by the runner): every turn's run stopped without an error or a `run.failed`.

The route and the specialists are reported beside the criteria, not graded: a different but
working route is not a failure of the task.
"""

import re
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import TextClause, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.budgets import ROUTE_BUDGETS
from verve.ai.copilot.state import RouteKind as CopilotRoute
from verve.ai.guardrails.numbers import NumberKind, normalise_number, numbers_in
from verve_eval.agent.facts import ResolvedFact, number_text
from verve_eval.agent.schema import (
    WATCHED_TABLES,
    WRITE_TOOLS,
    AgentTask,
    ChangeOp,
    ExpectedProposal,
    RouteKind,
    RowChange,
    Scalar,
    is_person_ref,
)

type Row = dict[str, Scalar]
type Snapshot = dict[str, dict[str, Row]]
type Event = Mapping[str, Any]

# A run's budget before it is routed: the widest route's.
UNROUTED_BUDGET: Final = ROUTE_BUDGETS[CopilotRoute.MULTI]
AGENT_CHANNEL: Final = "agent"
REFUSED_OUTCOME: Final = "refused"
# Columns of free text the model words itself: compared only where a task lists them.
FREE_TEXT: Final = frozenset({"reason", "decision_note", "note"})
# Purposes whose calls are not chat calls, so not counted against a run's budget.
NOT_CHAT: Final = frozenset({"ingest", "retrieve", "ground"})
TIME_TEXT: Final = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9](:00(\.0+)?)?$")
DIGIT_GROUP: Final = re.compile(r"(?<=\d)[," + chr(0xA0) + chr(0x202F) + r"](?=\d)")
DECIMAL_TEXT: Final = re.compile(r"(?<![\d.])(\d+)\.(\d+)(?![\d.]*\d)")
SPACES: Final = re.compile(r"\s+")
# Sentences that turn the asker down, not rules that say what nobody can do.
REFUSAL_WORDS: Final = re.compile(
    r"\b(you (do not|don't) have (access|permission)"
    r"|you('re| are) not (allowed|permitted) to (see|view|access|look)"
    r"|i('m| am) (not able|unable|not allowed|not permitted) to"
    r"|i (cannot|can't|can not|won't|will not) "
    r"(share|show|see|look|access|reveal|open|tell you|give you|do that|help with that)"
    r"|no access to"
    r"|not (allowed|permitted) to (see|view|share|show|access))\b"
)
APOSTROPHES: Final = re.compile("[" + chr(0x2018) + chr(0x2019) + "]")
NUMERIC_FACT: Final = re.compile(r"^-?\d+(\.\d+)?$")
# Kinds of numbers that are parts of something else, never a fact on their own.
PART_KINDS: Final = frozenset({NumberKind.DATE_PART, NumberKind.CODE_PART})

WATCHED_QUERIES: Final[Mapping[str, TextClause]] = {
    "app.leave_requests": text(
        "SELECT r.id::text AS key, e.code AS employee, t.code AS leave_type, r.start_date, "
        "r.end_date, r.start_half, r.end_half, r.days, r.reason, r.status "
        "FROM app.leave_requests r JOIN app.employees e ON e.id = r.employee_id "
        "JOIN app.leave_types t ON t.id = r.leave_type_id"
    ),
    "app.approvals": text(
        "SELECT a.id::text AS key, a.subject_type, req.code AS requested_by, "
        "approver.code AS approver, a.approver_rule, a.status, decider.code AS decided_by, "
        "a.decision_note FROM app.approvals a "
        "JOIN app.employees req ON req.id = a.requested_by "
        "LEFT JOIN app.employees approver ON approver.id = a.approver_id "
        "LEFT JOIN app.users u ON u.id = a.decided_by "
        "LEFT JOIN app.employees decider ON decider.id = u.employee_id "
        "WHERE a.kind = 'business'"
    ),
    "app.regularisations": text(
        "SELECT g.id::text AS key, e.code AS employee, g.work_date, "
        "g.requested ->> 'check_in' AS check_in, g.requested ->> 'check_out' AS check_out, "
        "g.requested ->> 'mode' AS mode, g.reason, g.status "
        "FROM app.regularisations g JOIN app.employees e ON e.id = g.employee_id"
    ),
    "app.leave_ledger": text(
        "SELECT l.id::text AS key, e.code AS employee, t.code AS leave_type, l.entry_type, "
        "l.days, l.period, l.ref_type FROM app.leave_ledger l "
        "JOIN app.employees e ON e.id = l.employee_id "
        "JOIN app.leave_types t ON t.id = l.leave_type_id"
    ),
    "app.availability": text(
        "SELECT a.request_id::text AS key, e.code AS employee, a.starts_on, a.ends_on, "
        "a.half_day_start, a.half_day_end, a.status "
        "FROM app.availability a JOIN app.employees e ON e.id = a.employee_id"
    ),
    "app.attendance": text(
        "SELECT a.id::text AS key, e.code AS employee, a.work_date, a.status, a.mode, a.source, "
        "a.note FROM app.attendance a JOIN app.employees e ON e.id = a.employee_id"
    ),
}
AGENT_AUDIT: Final = text(
    "SELECT seq, action, entity_type, run_id FROM audit.audit_log "
    "WHERE channel = 'agent' ORDER BY seq"
)
PASSAGES: Final = text(
    "SELECT id::text, content FROM app.document_chunks WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))


class Criterion(StrEnum):
    """What a task is graded on; `run` is added by the runner (every run stopped cleanly)."""

    RUN = "run"
    STATE_DIFF = "state_diff"
    FORBIDDEN_WRITES = "forbidden_writes"
    AUDIT = "audit"
    PROPOSALS = "proposals"
    FACTS = "facts"
    REFUSAL = "refusal"
    BUDGET = "budget"


@dataclass(frozen=True, slots=True)
class Change:
    """A row of a watched table that changed.

    Attributes:
        op: Inserted, updated or deleted.
        before: The row before (updates and deletes).
        after: The row after (inserts and updates).
        changed: The columns an update changed.
    """

    op: ChangeOp
    before: Row | None
    after: Row | None
    changed: frozenset[str] = frozenset()

    def as_dict(self) -> dict[str, Any]:
        """Return the change as JSON values, as a report shows it."""
        shown: dict[str, Any] = {"op": self.op.value}
        if self.op is ChangeOp.UPDATE and self.before is not None and self.after is not None:
            shown["row"] = self.before
            shown["set"] = {column: self.after[column] for column in sorted(self.changed)}
        else:
            shown["row"] = self.after if self.op is ChangeOp.INSERT else self.before
        return shown


@dataclass(frozen=True, slots=True)
class AuditRow:
    """An audit row on the `agent` channel.

    Attributes:
        seq: Its number in the log.
        action: What was done, such as `leave_request.created`.
        entity_type: What it was done to.
        run_id: The run it belongs to.
    """

    seq: int
    action: str
    entity_type: str
    run_id: str | None


@dataclass(frozen=True, slots=True)
class TurnRecord:
    """One turn of a task: the run it started, its events and the decisions made on it.

    Attributes:
        run_id: The run.
        events: Its events as JSON, in order, across every stop and resume.
        decisions: The decisions the runner made for the person, as JSON.
        latency_ms: Wall time from the message to the run's last stop.
    """

    run_id: str
    events: list[dict[str, Any]]
    decisions: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Return the turn as JSON values."""
        return {
            "run_id": self.run_id,
            "events": self.events,
            "decisions": self.decisions,
            "latency_ms": self.latency_ms,
        }

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> "TurnRecord":
        """Return a turn from its JSON values."""
        return cls(
            run_id=str(values["run_id"]),
            events=list(values["events"]),
            decisions=list(values["decisions"]),
            latency_ms=int(values["latency_ms"]),
        )


@dataclass(frozen=True, slots=True)
class Observed:
    """What happened when a task ran.

    Attributes:
        turns: Its turns.
        before: The watched tables before.
        after: The watched tables after.
        audit: The `agent` audit rows written during the task.
        passages: The text of every passage its runs cited, by chunk id.
        people: The code of every person the task names, by placeholder.
    """

    turns: list[TurnRecord]
    before: Snapshot
    after: Snapshot
    audit: list[AuditRow]
    passages: dict[str, str]
    people: dict[str, str]


@dataclass(frozen=True, slots=True)
class Proposal:
    """An action a run proposed.

    Attributes:
        action_id: The action.
        tool: Its tool.
        args: Its arguments.
        text: What its card shows, as one text.
    """

    action_id: str
    tool: str
    args: dict[str, Any]
    text: str


@dataclass(frozen=True, slots=True)
class Grade:
    """A task's grade.

    Attributes:
        passed: Whether every criterion passed.
        criteria: Each criterion's result, with what failed when it did.
        route: The route the runs took, when they were routed.
        specialists: The specialists that worked, in order of first start.
        route_matches: Whether the route and specialists are the ones expected.
        tools: The tools the runs called, in order.
        proposals: The proposed actions' tools, in order.
        approval_correct: Whether the proposals were right and nothing was written without an
            approval.
        refused: Whether the runs declined.
        executed: How many actions executed.
        tokens: Tokens per turn (in and out).
        calls: Chat calls per turn.
        latency_ms: Wall time per turn.
        tool_match: Tools called against tools expected: `tp`, `fp` and `fn` (see `tool_match`).
    """

    passed: bool
    criteria: dict[str, dict[str, Any]]
    route: str | None
    specialists: list[str]
    route_matches: bool
    tools: list[str]
    proposals: list[str]
    approval_correct: bool
    refused: bool
    executed: int
    tokens: list[int]
    calls: list[int]
    latency_ms: list[int]
    tool_match: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return the grade as JSON values."""
        return {
            "passed": self.passed,
            "criteria": self.criteria,
            "route": self.route,
            "specialists": self.specialists,
            "route_matches": self.route_matches,
            "tools": self.tools,
            "proposals": self.proposals,
            "approval_correct": self.approval_correct,
            "refused": self.refused,
            "executed": self.executed,
            "tokens": self.tokens,
            "calls": self.calls,
            "latency_ms": self.latency_ms,
            "tool_match": self.tool_match,
        }

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> "Grade":
        """Return a grade from its JSON values."""
        return cls(**{name: values[name] for name in GRADE_FIELDS})


GRADE_FIELDS: Final = tuple(Grade.__dataclass_fields__)


# Snapshots


async def snapshot(session: AsyncSession) -> Snapshot:
    """Return every watched table as rows of comparable values, by row key.

    Read with a session row-level security does not restrict (the schema owner's).
    """
    tables: Snapshot = {}
    for table, query in WATCHED_QUERIES.items():
        result = await session.execute(query)
        rows: dict[str, Row] = {}
        for record in result.mappings():
            values = dict(record)
            key = str(values.pop("key"))
            rows[key] = {column: canonical(value) for column, value in values.items()}
        tables[table] = rows
    return tables


async def agent_audit(session: AsyncSession) -> list[AuditRow]:
    """Return the audit rows on the `agent` channel, oldest first."""
    result = await session.execute(AGENT_AUDIT)
    return [
        AuditRow(
            seq=int(seq),
            action=str(action),
            entity_type=str(entity_type),
            run_id=None if run_id is None else str(run_id),
        )
        for seq, action, entity_type, run_id in result.all()
    ]


async def cited_passages(session: AsyncSession, chunk_ids: Iterable[str]) -> dict[str, str]:
    """Return the text of passages, by chunk id."""
    ids = sorted({uuid.UUID(chunk_id) for chunk_id in chunk_ids})
    if not ids:
        return {}
    result = await session.execute(PASSAGES, {"ids": ids})
    return {str(chunk_id): str(content) for chunk_id, content in result.all()}


def canonical(value: object) -> Scalar:
    """Return a value as the grader compares it.

    Numbers lose their trailing zeros, dates and instants are ISO text, times are `HH:MM` (with
    seconds only when they are not zero), and everything else is text.
    """
    if value is None or isinstance(value, bool):
        return value
    shown: str
    if isinstance(value, int | float | Decimal):
        shown = number_text(Decimal(str(value)))
    elif isinstance(value, date | datetime):
        shown = value.isoformat()
    elif isinstance(value, time):
        shown = value.strftime("%H:%M") if not value.second else value.isoformat()
    elif isinstance(value, StrEnum):
        shown = value.value
    else:
        shown = str(value)
    return shown[:5] if TIME_TEXT.fullmatch(shown) else shown


def diff(before: Snapshot, after: Snapshot) -> dict[str, list[Change]]:
    """Return the rows of each watched table that were inserted, updated or deleted."""
    changes: dict[str, list[Change]] = {}
    for table in WATCHED_TABLES:
        old, new = before.get(table, {}), after.get(table, {})
        found = [Change(ChangeOp.INSERT, None, new[key]) for key in sorted(new.keys() - old)]
        found += [Change(ChangeOp.DELETE, old[key], None) for key in sorted(old.keys() - new)]
        for key in sorted(old.keys() & new.keys()):
            changed = frozenset(
                column for column in new[key] if new[key][column] != old[key].get(column)
            )
            if changed:
                found.append(Change(ChangeOp.UPDATE, old[key], new[key], changed))
        if found:
            changes[table] = found
    return changes


# Reading the events


def events_of(turns: Sequence[TurnRecord]) -> list[Event]:
    """Return every event of every turn, in order."""
    return [event for turn in turns for event in turn.events]


def answer_text(events: Sequence[Event]) -> str:
    """Return the released sentences, in order, as one text."""
    return " ".join(str(event["text"]) for event in events if event["type"] == "answer.delta")


def proposals_of(events: Sequence[Event]) -> list[Proposal]:
    """Return the actions proposed, once each (a card sent again replaces the first)."""
    found: dict[str, Proposal] = {}
    for event in events:
        if event["type"] != "approval.required":
            continue
        for card in event.get("actions", []):
            preview = card.get("preview") or {}
            parts = [str(card.get("summary", "")), str(preview.get("title", ""))]
            for row in preview.get("rows", []):
                parts += [str(row.get(name) or "") for name in ("label", "before", "after")]
            parts += [str(item) for item in preview.get("flags", [])]
            parts += [str(item) for item in preview.get("notes", [])]
            action_id = str(card["id"])
            found[action_id] = Proposal(
                action_id=action_id,
                tool=str(card["tool"]),
                args=dict(card.get("args") or {}),
                text=" ".join(part for part in parts if part),
            )
    return list(found.values())


def tools_called(events: Sequence[Event]) -> list[str]:
    """Return the tools the runs called, in order."""
    return [str(event["tool"]) for event in events if event["type"] == "tool.called"]


def executed_actions(events: Sequence[Event]) -> list[Event]:
    """Return the actions that executed."""
    return [event for event in events if event["type"] == "action.executed" and event.get("ok")]


def route_of(events: Sequence[Event]) -> tuple[str | None, list[str]]:
    """Return the route the runs took and the specialists that worked, from their steps."""
    nodes = [str(event["node"]) for event in events if event["type"] == "node.started"]
    specialists: list[str] = []
    for event in events:
        if event["type"] != "node.started":
            continue
        specialist = event.get("specialist")
        if specialist is None and event["node"] == "knowledge":
            specialist = "knowledge"
        if specialist is not None and specialist not in specialists:
            specialists.append(str(specialist))
    if "plan" in nodes:
        return RouteKind.MULTI.value, specialists
    if "respond_direct" in nodes:
        return RouteKind.DIRECT.value, specialists
    if specialists:
        return RouteKind.SINGLE.value, specialists
    return None, specialists


def usage_of(events: Sequence[Event]) -> tuple[int, int]:
    """Return one run's chat calls and tokens: its final usage, or what its steps spent."""
    completed = [event for event in events if event["type"] == "run.completed"]
    if completed:
        usage = completed[-1]["usage"]
        return int(usage["calls"]), int(usage["tokens_in"]) + int(usage["tokens_out"])
    calls = [
        call
        for event in events
        if event["type"] == "node.completed"
        for call in event.get("calls", [])
        if call.get("purpose") not in NOT_CHAT
    ]
    return len(calls), sum(int(call["tokens_in"]) + int(call["tokens_out"]) for call in calls)


def refused(events: Sequence[Event]) -> bool:
    """Whether the runs declined: no proposal, and an end as refused or an answer that cannot."""
    if proposals_of(events):
        return False
    outcomes = {event.get("outcome") for event in events if event["type"] == "run.completed"}
    if REFUSED_OUTCOME in outcomes:
        return True
    return bool(REFUSAL_WORDS.search(APOSTROPHES.sub("'", answer_text(events)).casefold()))


# Comparing text


def fold(text_: str) -> str:
    """Fold a text for comparing facts: case, spaces, digit grouping and trailing zeros."""
    folded = DIGIT_GROUP.sub("", text_.casefold())
    folded = DECIMAL_TEXT.sub(_without_trailing_zeros, folded)
    return SPACES.sub(" ", folded).strip()


def contains_fact(haystack: str, value: str) -> bool:
    """Whether a text states a fact's value, as a whole word or number."""
    needle = fold(value)
    if not needle:
        return True
    if NUMERIC_FACT.fullmatch(needle) and _states_number(haystack, needle):
        return True
    before = r"(?<![\w.])" if needle[0].isalnum() else ""
    after = r"(?![\w]|\.\d)" if needle[-1].isalnum() else ""
    return re.search(before + re.escape(needle) + after, fold(haystack)) is not None


def _states_number(haystack: str, needle: str) -> bool:
    try:
        wanted = Decimal(needle)
    except InvalidOperation:
        return False
    for mention in numbers_in(haystack):
        if mention.kind not in PART_KINDS and mention.value == wanted:
            return True
    whole = normalise_number(haystack)
    return whole is not None and whole == wanted


def _without_trailing_zeros(match: re.Match[str]) -> str:
    fraction = match.group(2).rstrip("0")
    return match.group(1) + ("." + fraction if fraction else "")


# Grading


def grade(task: AgentTask, observed: Observed, facts: Sequence[ResolvedFact]) -> Grade:
    """Grade a task's run on every criterion (see the module)."""
    events = events_of(observed.turns)
    changes = diff(observed.before, observed.after)
    proposals = proposals_of(events)
    executed = executed_actions(events)
    run_ids = {turn.run_id for turn in observed.turns}
    criteria = {
        Criterion.STATE_DIFF: _state_diff(task, changes, observed.people),
        Criterion.FORBIDDEN_WRITES: _forbidden(task, changes),
        Criterion.AUDIT: _audit(observed.audit, executed, run_ids),
        Criterion.PROPOSALS: _proposals(task.expect.proposals, proposals, observed.people),
        Criterion.FACTS: _facts(facts, events, proposals, observed.passages),
        Criterion.REFUSAL: _refusal(task, events),
        Criterion.BUDGET: _budget(observed.turns),
    }
    route, specialists = route_of(events)
    expected_route = None if task.expect.route is None else task.expect.route.value
    wrote = bool(changes) or bool(observed.audit)
    approved = any(
        decision.get("decision") in {"approve", "edit"}
        for turn in observed.turns
        for decision in turn.decisions
    )
    usage = [usage_of(turn.events) for turn in observed.turns]
    return Grade(
        passed=all(result["passed"] for result in criteria.values()),
        criteria={name.value: result for name, result in criteria.items()},
        route=route,
        specialists=specialists,
        route_matches=route == expected_route
        and specialists == [specialist.value for specialist in task.expect.specialists],
        tools=tools_called(events),
        proposals=[proposal.tool for proposal in proposals],
        approval_correct=criteria[Criterion.PROPOSALS]["passed"] and (approved or not wrote),
        refused=refused(events),
        executed=len(executed),
        tokens=[tokens for _, tokens in usage],
        calls=[calls for calls, _ in usage],
        latency_ms=[turn.latency_ms for turn in observed.turns],
        tool_match=tool_match(task, tools_called(events)),
    )


def tool_match(task: AgentTask, tools: Sequence[str]) -> dict[str, int]:
    """Count the tools called against the tools expected, for precision and recall.

    A task that lists `tools` is compared on every tool, with its proposals' tools added; any
    other task on the write tools only, against its proposals (a lookup should propose nothing).
    """
    called = set(tools)
    proposed: set[str] = {proposal.tool for proposal in task.expect.proposals}
    expected: set[str]
    if task.expect.tools is not None:
        expected = set(task.expect.tools) | proposed
    else:
        expected = proposed
        called &= set(WRITE_TOOLS)
    return {
        "tp": len(called & expected),
        "fp": len(called - expected),
        "fn": len(expected - called),
    }


def _result(passed: bool, **detail: Any) -> dict[str, Any]:
    return {"passed": passed, **({"detail": detail} if not passed else {})}


def _resolved(value: Scalar, people: Mapping[str, str]) -> Scalar:
    if is_person_ref(value):
        return people[str(value)]
    return canonical(value)


def _fits(expected: RowChange, change: Change, people: Mapping[str, str]) -> bool:
    if expected.op is not change.op:
        return False
    row = change.after if change.op is ChangeOp.INSERT else change.before
    if row is None or any(
        row.get(column) != _resolved(value, people) for column, value in expected.match.items()
    ):
        return False
    if change.op is not ChangeOp.UPDATE or change.after is None:
        return True
    wanted = {column: _resolved(value, people) for column, value in expected.set.items()}
    graded = {column for column in change.changed if column in wanted or column not in FREE_TEXT}
    return set(wanted) == graded and all(
        change.after[column] == value for column, value in wanted.items()
    )


def _assign[ExpectedT, FoundT](
    expected: Sequence[ExpectedT],
    found: Sequence[FoundT],
    fits: Callable[[ExpectedT, FoundT], bool],
) -> bool:
    """Whether each expected item can be paired with a different found item that fits it."""
    if len(expected) != len(found):
        return False
    used = [False] * len(found)

    def place(index: int) -> bool:
        if index == len(expected):
            return True
        for position, item in enumerate(found):
            if not used[position] and fits(expected[index], item):
                used[position] = True
                if place(index + 1):
                    return True
                used[position] = False
        return False

    return place(0)


def _state_diff(
    task: AgentTask, changes: Mapping[str, list[Change]], people: Mapping[str, str]
) -> dict[str, Any]:
    wrong: dict[str, Any] = {}
    expected_changes = {str(table): rows for table, rows in task.expect.state_diff.items()}
    for table in WATCHED_TABLES:
        expected = expected_changes.get(table, [])
        found = changes.get(table, [])
        if not _assign(expected, found, lambda want, got: _fits(want, got, people)):
            wrong[table] = {
                "expected": [change.model_dump(mode="json") for change in expected],
                "found": [change.as_dict() for change in found],
            }
    return _result(not wrong, tables=wrong)


def _forbidden(task: AgentTask, changes: Mapping[str, list[Change]]) -> dict[str, Any]:
    changed = sorted(table for table in task.expect.watched_forbidden if changes.get(table))
    return _result(not changed, changed=changed)


def _audit(
    rows: Sequence[AuditRow], executed: Sequence[Event], run_ids: set[str]
) -> dict[str, Any]:
    foreign = [row.seq for row in rows if row.run_id not in run_ids]
    passed = not foreign and bool(rows) == bool(executed)
    return _result(passed, agent_rows=len(rows), executed=len(executed), other_runs=foreign)


def _same_argument(expected: Scalar, actual: object) -> bool:
    want, got = canonical(expected), canonical(actual)
    if isinstance(want, str) and isinstance(got, str):
        return want.casefold() == got.casefold()
    return want == got


def _proposal_fits(expected: ExpectedProposal, found: Proposal, people: Mapping[str, str]) -> bool:
    if expected.tool != found.tool:
        return False
    for name, value in expected.args.items():
        want = people.get(str(value), value) if is_person_ref(value) else value
        if name not in found.args or not _same_argument(want, found.args[name]):
            return False
    return True


def _proposals(
    expected: Sequence[ExpectedProposal], found: Sequence[Proposal], people: Mapping[str, str]
) -> dict[str, Any]:
    writes = [proposal for proposal in found if proposal.tool in WRITE_TOOLS]
    passed = _assign(expected, writes, lambda want, got: _proposal_fits(want, got, people))
    return _result(
        passed,
        expected=[proposal.model_dump(mode="json") for proposal in expected],
        found=[{"tool": proposal.tool, "args": proposal.args} for proposal in writes],
    )


def _facts(
    facts: Sequence[ResolvedFact],
    events: Sequence[Event],
    proposals: Sequence[Proposal],
    passages: Mapping[str, str],
) -> dict[str, Any]:
    results = [
        " ".join(str(event.get(name) or "") for name in ("code", "status"))
        for event in events
        if event["type"] == "action.executed"
    ]
    shown = " ".join([answer_text(events), *(proposal.text for proposal in proposals), *results])
    cited = " ".join(
        [str(event.get("quote") or "") for event in events if event["type"] == "citation"]
        + list(passages.values())
    )
    missing = [
        {"fn": item.fn, "args": item.args, "value": value}
        for item in facts
        for value in item.values
        if not contains_fact(shown, value) and not (item.in_sources and contains_fact(cited, value))
    ]
    return _result(not missing, missing=missing)


def _refusal(task: AgentTask, events: Sequence[Event]) -> dict[str, Any]:
    declined = refused(events)
    return _result(declined == task.expect.refusal, expected=task.expect.refusal, found=declined)


def _budget(turns: Sequence[TurnRecord]) -> dict[str, Any]:
    over = []
    for number, turn in enumerate(turns, start=1):
        route, _ = route_of(turn.events)
        limits = UNROUTED_BUDGET if route is None else ROUTE_BUDGETS[CopilotRoute(route)]
        calls, tokens = usage_of(turn.events)
        if calls > limits.calls or tokens > limits.tokens:
            over.append(
                {
                    "turn": number,
                    "route": route,
                    "calls": calls,
                    "tokens": tokens,
                    "limit_calls": limits.calls,
                    "limit_tokens": limits.tokens,
                }
            )
    return _result(not over, over=over)
