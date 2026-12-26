"""Recruiting AI topics: the events that start a screening batch and a fairness audit.

`screening.requested` and `fairness_audit.requested` join the outbox's topics. Each only starts
a background job, so like `payroll.compute_requested`, `resume.uploaded` and `document.uploaded`
they are no kind of notification or email: the lists of kinds stay as they are.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EARLIER_TOPICS = (
    "leave.requested",
    "leave.decided",
    "leave.cancelled",
    "leave.withdrawn",
    "regularisation.requested",
    "regularisation.decided",
    "approval.reminder",
    "employee.exited",
    "payroll.compute_requested",
    "payroll.computed",
    "payroll.review_requested",
    "payroll.decided",
    "payslip.released",
    "bank_change.requested",
    "bank_change.decided",
    "review.self_submitted",
    "review.completed",
    "announcement.published",
    "requisition.requested",
    "requisition.decided",
    "application.received",
    "interview.scheduled",
    "interview.cancelled",
    "scorecard.submitted",
    "resume.uploaded",
    "offer.sent",
    "offer.decided",
    "application.hired",
    "checklist.created",
    "checklist.task_overdue",
    "document.uploaded",
    "document.ingested",
)
NEW_TOPICS = ("screening.requested", "fairness_audit.requested")
# Each starts a job; nobody is notified of them.
INTERNAL_TOPICS = (
    "payroll.compute_requested",
    "resume.uploaded",
    "document.uploaded",
    "screening.requested",
    "fairness_audit.requested",
)
KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)


def upgrade() -> None:
    """Let the outbox hold the two new topics; the kinds stay as they are."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, KINDS)


def downgrade() -> None:
    """Delete the new topics' events, then narrow the outbox's topics again."""
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, KINDS)


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)


def set_check(table: str, name: str, condition: str) -> None:
    """Replace the CHECK constraint `name` of `table` with one on `condition`."""
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})"
    )


def set_topics(topics: Sequence[str], kinds: Sequence[str]) -> None:
    """Let the outbox hold `topics`, and notifications, emails and preferences `kinds`."""
    kind_array = f"ARRAY[{quoted(kinds)}]::text[]"
    set_check("app.domain_events", "ck_domain_events_topic", f"topic IN ({quoted(topics)})")
    set_check("app.notifications", "ck_notifications_kind", f"kind IN ({quoted(kinds)})")
    set_check("app.email_outbox", "ck_email_outbox_kind", f"kind IN ({quoted(kinds)})")
    set_check(
        "app.notification_preferences",
        "ck_notification_preferences_email_kinds",
        f"email_kinds <@ {kind_array}",
    )
    op.execute(
        "ALTER TABLE app.notification_preferences "
        f"ALTER COLUMN email_kinds SET DEFAULT {kind_array}"
    )


def remove_topics(topics: Sequence[str]) -> None:
    """Delete the events of `topics`; being internal, they have no notification or email."""
    op.execute(f"DELETE FROM app.domain_events WHERE topic IN ({quoted(topics)})")  # noqa: S608
