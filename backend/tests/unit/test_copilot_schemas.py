"""The assistant's tables and bodies agree: the migrations' value lists, the enums, the saver's DDL.

The checkpoint tables are the LangGraph saver's own, created by a migration from a frozen copy of
its statements; the copy must stay the statements the installed saver would run itself. The
suggested prompts come by role and page, the page's own first, at most four, each once.
"""

import re
import secrets
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from types import ModuleType
from typing import Any, Final

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from langgraph.checkpoint.postgres.base import MIGRATIONS
from pydantic import ValidationError

from verve.ai.copilot.models import (
    ActionStatus,
    ChatRole,
    DecisionChannel,
    FeedbackRating,
    FeedbackTag,
    RunEventType,
    RunStatus,
)
from verve.ai.copilot.schemas import (
    CHART_ROWS_MAX,
    MAX_SUGGESTIONS,
    RUN_EVENTS,
    TERMINAL_EVENTS,
    ActionCard,
    CopilotRunSummary,
    RunChartEvent,
    RunFeedbackIn,
    RunQueuedEvent,
    server_sent,
)
from verve.ai.copilot.state import RunOutcome
from verve.ai.copilot.suggestions import suggestions_for
from verve.ai.tools.base import Risk
from verve.core.security import Role
from verve.modules.approvals.models import ApprovalKind, ApproverRule, SubjectType
from verve.ops.migrations import alembic_config

NOW: Final = datetime(2026, 10, 26, 10, 0, tzinfo=UTC)
PREVIEW: Final = {"title": "Casual leave", "rows": [{"label": "Days", "after": "2"}]}


def revision(number: str) -> ModuleType:
    """The migration module of a revision, loaded by Alembic."""
    script = ScriptDirectory.from_config(alembic_config()).get_revision(number)
    assert script is not None
    return script.module


def normalised(statement: str) -> str:
    """A statement with its whitespace folded, as Postgres reads it."""
    return re.sub(r"\s+", " ", statement).strip()


def values(enum: type[StrEnum]) -> tuple[str, ...]:
    return tuple(member.value for member in enum)


# The saver's tables


def test_the_migration_runs_the_savers_own_statements_in_its_schema() -> None:
    copied = revision("0026").SAVER_MIGRATIONS

    # The copy names the schema and builds indexes inside the migration's transaction; the
    # statements are otherwise the saver's, one for one, in its order.
    assert len(copied) == len(MIGRATIONS) == 10
    for ours, pinned in zip(copied, MIGRATIONS, strict=True):
        assert normalised(ours.replace("langgraph.", "")) == normalised(
            pinned.replace(" CONCURRENTLY", "")
        )


def test_the_migration_records_every_saver_migration_as_done(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Offline mode renders SQL without connecting; nothing listens on port 1.
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    command.upgrade(alembic_config(url), "0025:0026", sql=True)

    output = capsys.readouterr().out
    ledger = "INSERT INTO langgraph.checkpoint_migrations (v) VALUES "
    versions = ", ".join(f"({version})" for version in range(len(MIGRATIONS)))
    assert f"{ledger}{versions};" in output
    assert "CONCURRENTLY" not in output
    assert "CREATE TABLE IF NOT EXISTS langgraph.checkpoints (" in output


# The value lists of the tables and the enums of the code


@pytest.mark.parametrize(
    ("listed", "enum"),
    [
        (revision("0023").RUN_STATUSES, RunStatus),
        (revision("0023").OUTCOMES, RunOutcome),
        (revision("0023").EVENT_TYPES, RunEventType),
        (revision("0023").CHAT_ROLES, ChatRole),
        (revision("0023").RATINGS, FeedbackRating),
        (revision("0023").FEEDBACK_TAGS, FeedbackTag),
        (revision("0024").STATUSES, ActionStatus),
        (revision("0024").RISKS, Risk),
        (revision("0024").CHANNELS, DecisionChannel),
    ],
    ids=lambda value: value.__name__ if isinstance(value, type) else "",
)
def test_every_value_a_table_accepts_is_one_the_code_knows(
    listed: tuple[str, ...], enum: type[StrEnum]
) -> None:
    assert listed == values(enum)


def test_the_approvals_accept_the_assistants_subject_kind_and_rule() -> None:
    approvals = revision("0024")
    rubrics = revision("0029")
    mcp = revision("0038")

    # 0029 widens the subjects again (a rubric's approval), and 0038 once more (a change asked for
    # through an AI connection); the kinds and rules stay 0024's.
    assert rubrics.EARLIER_SUBJECTS == approvals.EARLIER_SUBJECTS + approvals.NEW_SUBJECTS
    assert mcp.EARLIER_SUBJECTS == rubrics.EARLIER_SUBJECTS + rubrics.NEW_SUBJECTS
    assert set(mcp.EARLIER_SUBJECTS + mcp.NEW_SUBJECTS) == set(values(SubjectType))
    assert values(ApprovalKind) == approvals.EARLIER_KINDS + approvals.NEW_KINDS
    assert values(ApproverRule) == approvals.EARLIER_RULES + approvals.NEW_RULES


def test_open_runs_are_those_one_conversation_holds_one_of() -> None:
    assert set(revision("0023").OPEN_STATUSES) == {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.WAITING_APPROVAL,
        RunStatus.INTERRUPTED,
    }


# Events and bodies


def test_every_event_type_has_its_event_and_the_stream_names_it() -> None:
    mapping = RUN_EVENTS.json_schema()["discriminator"]["mapping"]

    assert set(mapping) == set(values(RunEventType))
    terminal = {
        RunEventType.RUN_COMPLETED,
        RunEventType.RUN_FAILED,
        RunEventType.RUN_CANCELLED,
        RunEventType.RUN_INTERRUPTED,
    }
    assert terminal == TERMINAL_EVENTS


def test_an_event_goes_out_with_its_number_as_the_id() -> None:
    event = RunQueuedEvent(seq=7, ts=NOW, position=1, wait_seconds=5)

    sent = server_sent(event)

    assert (sent.id, sent.event) == ("7", "run.queued")
    assert RUN_EVENTS.validate_json(sent.raw_data or "") == event


def test_a_queue_position_starts_at_one() -> None:
    with pytest.raises(ValidationError):
        RunQueuedEvent(seq=1, ts=NOW, position=0, wait_seconds=0)


def chart(rows: int) -> dict[str, Any]:
    """Return a chart event's body with `rows` rows of leavers by department."""
    return {
        "type": "chart",
        "seq": 9,
        "ts": NOW.isoformat(),
        "task_id": "t1",
        "question": "Attrition by department, last two quarters",
        "sql": "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly "
        "GROUP BY department LIMIT 1000",
        "chart": {"type": "bar", "title": "Leavers", "x": "department", "y": ["leavers"]},
        "columns": [
            {"name": "department", "kind": "text"},
            {"name": "leavers", "kind": "number"},
        ],
        "rows": [[f"Department {number}", number] for number in range(rows)],
        "row_count": rows,
    }


def test_a_chart_goes_out_with_its_statement_chart_and_rows() -> None:
    event = RUN_EVENTS.validate_python(chart(2))

    sent = server_sent(event)

    assert isinstance(event, RunChartEvent)
    assert (sent.id, sent.event) == ("9", "chart")
    assert RUN_EVENTS.validate_json(sent.raw_data or "") == event
    assert event.rows == [["Department 0", 0], ["Department 1", 1]]


def test_a_chart_carries_at_most_two_hundred_rows() -> None:
    assert RUN_EVENTS.validate_python(chart(CHART_ROWS_MAX)).type == "chart"
    with pytest.raises(ValidationError):
        RUN_EVENTS.validate_python(chart(CHART_ROWS_MAX + 1))


def card(**changes: Any) -> dict[str, Any]:
    body = {
        "id": str(uuid.uuid4()),
        "ordinal": 1,
        "tool": "request_leave",
        "summary": "Casual leave, Thu 29 Oct - Fri 30 Oct 2026, 2 days",
        "preview": PREVIEW,
        "preview_sha256": "a" * 64,
        "risk": "low",
        "status": "proposed",
        "editable": ["start_date", "end_date"],
        "expires_at": NOW.isoformat(),
        "args": {"leave_type": "CL", "start_date": "2026-10-29", "end_date": "2026-10-30"},
    }
    return body | changes


def test_an_action_card_carries_the_arguments_an_edit_starts_from() -> None:
    parsed = ActionCard.model_validate(card())

    assert parsed.args["leave_type"] == "CL"
    with pytest.raises(ValidationError):
        ActionCard.model_validate({key: value for key, value in card().items() if key != "args"})


@pytest.mark.parametrize(
    "body",
    [
        {"rating": "down", "tags": ["slow"]},
        {"rating": "down", "tags": ["wrong", "wrong"]},
        {"rating": "up", "comment": "x" * 501},
        {"rating": "sideways"},
    ],
    ids=["unknown-tag", "repeated-tag", "long-comment", "unknown-rating"],
)
def test_feedback_takes_only_what_its_table_keeps(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RunFeedbackIn.model_validate(body)


def test_feedback_with_tags_and_a_comment_is_accepted() -> None:
    feedback = RunFeedbackIn.model_validate(
        {"rating": "down", "tags": ["wrong", "too_slow"], "comment": "The dates were off."}
    )

    assert feedback.tags == [FeedbackTag.WRONG, FeedbackTag.TOO_SLOW]


def test_a_run_in_a_list_carries_its_asker_start_and_spend() -> None:
    body: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "thread_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "user_name": "Priya Nair",
        "status": "queued",
        "outcome": None,
        "route": None,
        "message": "How many casual leaves do I have left?",
        "queued_at": "2026-12-01T09:00:00Z",
        "started_at": None,
        "ended_at": None,
        "usage": {"calls": 2, "tokens_in": 900, "tokens_out": 120, "active_ms": 4200},
    }

    summary = CopilotRunSummary.model_validate(body)

    assert (summary.user_name, summary.started_at, summary.usage.calls) == ("Priya Nair", None, 2)
    for field in ("user_name", "started_at", "usage"):
        with pytest.raises(ValidationError):
            CopilotRunSummary.model_validate({k: v for k, v in body.items() if k != field})


def messages_for(role: Role, page: str | None) -> list[str]:
    return [prompt.message for prompt in suggestions_for(role, page).prompts]


def test_a_pages_own_prompts_come_first_then_the_roles() -> None:
    on_payslips = messages_for(Role.EMPLOYEE, "/app/payslips")

    assert on_payslips == [
        "Explain my latest payslip.",
        "Why is my net pay different from the month before?",
        "How much leave do I have left this year?",
        "When is the next public holiday?",
    ]


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize(
    "page", [None, "/app", "/app/leave", "/app/leave/requests", "/app/people", "/app/recruiting"]
)
def test_at_most_four_prompts_each_once(role: Role, page: str | None) -> None:
    messages = messages_for(role, page)

    assert 1 <= len(messages) <= MAX_SUGGESTIONS
    assert len(set(messages)) == len(messages)


def test_a_prompt_offered_on_a_page_is_offered_below_it_and_nowhere_else() -> None:
    apply = "Apply for casual leave next Thursday and Friday."

    assert apply in messages_for(Role.EMPLOYEE, "/app/leave")
    assert apply in messages_for(Role.EMPLOYEE, "/app/leave/requests")
    assert apply not in messages_for(Role.EMPLOYEE, "/app/leaves")
    assert apply not in messages_for(Role.EMPLOYEE, None)


def test_prompts_for_leads_stay_with_leads() -> None:
    team = "Who in my team is on leave next week?"
    roles = "Which requisitions are open right now?"

    assert team in messages_for(Role.MANAGER, "/app/leave")
    assert team not in messages_for(Role.EMPLOYEE, "/app/leave")
    assert roles in messages_for(Role.HR, None)
    assert roles not in messages_for(Role.EMPLOYEE, "/app/recruiting")
