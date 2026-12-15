"""A reference from leave requests and regularisations to the assistant's action that made them.

`agent_action_ref` holds `<run id>:<action id>` on every leave request and attendance correction
the assistant created for someone after they approved it, and nothing on the others. Each column
has a unique index, so executing the same approved action twice can never create a second
record: the second insert breaks the index, and the executor reads the first record back. The
reference is never cleared and never expires.

No policy or privilege changes: the tables' existing INSERT policies already let a person create
their own requests, and the column belongs to the row like any other.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("leave_requests", "regularisations")
# Two UUIDs in their canonical text form, joined by a colon: the run's, then the action's.
REF_PATTERN = "^[0-9a-f-]{36}:[0-9a-f-]{36}$"


def upgrade() -> None:
    """Add the reference column, its shape check and its unique index to both tables."""
    for table in TABLES:
        op.execute(f"ALTER TABLE app.{table} ADD COLUMN agent_action_ref text")
        op.execute(
            f"ALTER TABLE app.{table} ADD CONSTRAINT ck_{table}_agent_action_ref "
            f"CHECK (agent_action_ref ~ '{REF_PATTERN}')"
        )
        op.execute(
            f"CREATE UNIQUE INDEX uq_{table}_agent_action_ref ON app.{table} (agent_action_ref)"
        )


def downgrade() -> None:
    """Drop the index, the check and the column again."""
    for table in reversed(TABLES):
        op.execute(f"DROP INDEX app.uq_{table}_agent_action_ref")
        op.execute(f"ALTER TABLE app.{table} DROP CONSTRAINT ck_{table}_agent_action_ref")
        op.execute(f"ALTER TABLE app.{table} DROP COLUMN agent_action_ref")
