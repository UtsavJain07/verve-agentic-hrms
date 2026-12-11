"""Approvals: one table for every decision someone has to take on someone else's request.

Each row names its subject (a leave request or an attendance regularisation), who asked, the
rule that picked the approver (their manager, the manager's manager, or HR) and, unless HR as a
group decides, the approver. A subject has at most one pending approval at a time.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the approvals table."""
    op.execute(
        """
        CREATE TABLE app.approvals (
            id uuid NOT NULL DEFAULT uuidv7(),
            subject_type text NOT NULL,
            subject_id uuid NOT NULL,
            kind text NOT NULL,
            requested_by uuid NOT NULL,
            approver_rule text NOT NULL,
            approver_id uuid,
            status text NOT NULL,
            decision_note text,
            decided_by uuid,
            decided_at timestamptz,
            due_at timestamptz NOT NULL,
            reminded_on date,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL,
            CONSTRAINT pk_approvals PRIMARY KEY (id),
            CONSTRAINT fk_approvals_requested_by_employees
                FOREIGN KEY (requested_by) REFERENCES app.employees (id),
            CONSTRAINT fk_approvals_approver_id_employees
                FOREIGN KEY (approver_id) REFERENCES app.employees (id),
            CONSTRAINT fk_approvals_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES app.users (id),
            CONSTRAINT ck_approvals_subject_type
                CHECK (subject_type IN ('leave_request', 'regularisation')),
            CONSTRAINT ck_approvals_kind CHECK (kind IN ('business')),
            CONSTRAINT ck_approvals_approver_rule
                CHECK (approver_rule IN ('manager', 'skip_level', 'hr')),
            CONSTRAINT ck_approvals_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled', 'expired')),
            -- HR decides as a group; every other rule names one approver.
            CONSTRAINT ck_approvals_approver
                CHECK ((approver_rule = 'hr') = (approver_id IS NULL)),
            CONSTRAINT ck_approvals_not_own_approver CHECK (approver_id <> requested_by),
            CONSTRAINT ck_approvals_decision CHECK (
                status NOT IN ('approved', 'rejected')
                OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_approvals_subject_type_subject_id_pending "
        "ON app.approvals (subject_type, subject_id) WHERE status = 'pending'"
    )
    op.execute(
        "CREATE INDEX ix_approvals_approver_id_status ON app.approvals (approver_id, status)"
    )
    op.execute("CREATE INDEX ix_approvals_requested_by ON app.approvals (requested_by)")
    op.execute(
        "CREATE INDEX ix_approvals_due_at_pending ON app.approvals (due_at) "
        "WHERE status = 'pending'"
    )


def downgrade() -> None:
    """Drop the approvals table."""
    op.execute("DROP TABLE app.approvals")
