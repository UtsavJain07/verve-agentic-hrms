"""Job rubrics: the weighted criteria a job's applications are screened against, and their approval.

A rubric is a revision of a job's criteria (four to eight, each with an id `c1` to `c8`, a name,
a description, a whole-number weight and whether it is a must-have; code keeps the weights adding
up to 100 and the names distinct). A model may draft it from the job description, or HR writes it
by hand; either way it starts as a draft. Sending it for approval opens an approval that HR
decides, never its author. An approved revision is final: a later approved revision supersedes
it. A job has at most one approved revision, and at most one draft or pending one.

Row-level security, one policy per cell as in the earlier revisions: HR, admins, the system and
the job's hiring manager read a job's rubrics; HR, admins and the system write them; none is ever
deleted.

The approvals table widens too: an approval may decide a rubric (`rubric`, kind `business`, rule
`hr`).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029"
down_revision: str | Sequence[str] | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EARLIER_SUBJECTS = (
    "leave_request",
    "regularisation",
    "payroll_run",
    "bank_change",
    "requisition",
    "agent_action",
)
NEW_SUBJECTS = ("rubric",)
STATUSES = ("draft", "pending_approval", "approved", "rejected", "superseded")
# The statuses of a revision that went past its draft, and those someone decided.
SUBMITTED = ("pending_approval", "approved", "rejected", "superseded")
DECIDED = ("approved", "rejected", "superseded")
OPEN = ("draft", "pending_approval")
SOURCES = ("live", "fake")
MIN_CRITERIA = 4
MAX_CRITERIA = 8
MODEL_MAX = 100
PROMPT_ID_MAX = 100

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


def hiring_manager_of(table: str) -> str:
    """Return the condition "I am the hiring manager of the row's requisition"."""
    mine = f"r.id = {table}.requisition_id AND r.hiring_manager_id = {ME}"
    # Built only from this module's constants; nothing here comes from input.
    return f"EXISTS (SELECT 1 FROM app.requisitions r WHERE {mine})"  # noqa: S608


PEOPLE_ADMINS = role_in("hr", "admin", "system")
READERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('job_rubrics')}"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. There is
# no DELETE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.job_rubrics", "SELECT", READERS),
    ("app.job_rubrics", "INSERT", PEOPLE_ADMINS),
    ("app.job_rubrics", "UPDATE", PEOPLE_ADMINS),
)


def upgrade() -> None:
    """Let an approval decide a rubric, then create the rubrics, their policies and privileges."""
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS + NEW_SUBJECTS)})",
    )
    create_job_rubrics()
    op.execute("ALTER TABLE app.job_rubrics ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE DELETE ON app.job_rubrics FROM verve_app")


def downgrade() -> None:
    """Drop the rubrics and their approvals, then narrow the approvals' subjects again."""
    op.execute("DROP TABLE app.job_rubrics")
    op.execute(
        f"DELETE FROM app.approvals WHERE subject_type IN ({quoted(NEW_SUBJECTS)})"  # noqa: S608
    )
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS)})",
    )


def create_job_rubrics() -> None:
    """Create the rubrics and the indexes that keep one approved and one open revision a job."""
    op.execute(
        f"""
        CREATE TABLE app.job_rubrics (
            id uuid NOT NULL DEFAULT uuidv7(),
            requisition_id uuid NOT NULL,
            revision integer NOT NULL,
            status text NOT NULL,
            criteria jsonb NOT NULL,
            drafted_by_ai boolean NOT NULL,
            model text,
            prompt_id text,
            prompt_version integer,
            request_sha256 char(64),
            source text,
            created_by uuid NOT NULL,
            approval_id uuid,
            submitted_at timestamptz,
            decided_at timestamptz,
            decided_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_job_rubrics PRIMARY KEY (id),
            CONSTRAINT uq_job_rubrics_requisition_id_revision UNIQUE (requisition_id, revision),
            CONSTRAINT fk_job_rubrics_requisition_id_requisitions
                FOREIGN KEY (requisition_id) REFERENCES app.requisitions (id),
            CONSTRAINT fk_job_rubrics_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT fk_job_rubrics_approval_id_approvals
                FOREIGN KEY (approval_id) REFERENCES app.approvals (id),
            CONSTRAINT fk_job_rubrics_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES app.users (id),
            CONSTRAINT ck_job_rubrics_revision CHECK (revision >= 1),
            CONSTRAINT ck_job_rubrics_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_job_rubrics_criteria CHECK (
                jsonb_typeof(criteria) = 'array'
                AND jsonb_array_length(criteria) BETWEEN {MIN_CRITERIA} AND {MAX_CRITERIA}
            ),
            CONSTRAINT ck_job_rubrics_model CHECK (char_length(model) BETWEEN 1 AND {MODEL_MAX}),
            CONSTRAINT ck_job_rubrics_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {PROMPT_ID_MAX}),
            CONSTRAINT ck_job_rubrics_prompt_version CHECK (prompt_version >= 1),
            CONSTRAINT ck_job_rubrics_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_job_rubrics_source CHECK (source IN ({quoted(SOURCES)})),
            -- A rubric written by hand names no prompt; one a model drafted always does.
            CONSTRAINT ck_job_rubrics_drafted CHECK (drafted_by_ai = (prompt_id IS NOT NULL)),
            -- The approval is set exactly once the revision went past its draft.
            CONSTRAINT ck_job_rubrics_approval CHECK (
                (approval_id IS NOT NULL AND submitted_at IS NOT NULL)
                = (status IN ({quoted(SUBMITTED)}))
            ),
            -- Who decided and when: set exactly once the approval was decided.
            CONSTRAINT ck_job_rubrics_decided CHECK (
                CASE WHEN status IN ({quoted(DECIDED)})
                    THEN decided_at IS NOT NULL AND decided_by IS NOT NULL
                    ELSE decided_at IS NULL AND decided_by IS NULL
                END
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_job_rubrics_requisition_id_approved "
        "ON app.job_rubrics (requisition_id) WHERE status = 'approved'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_job_rubrics_requisition_id_open "
        f"ON app.job_rubrics (requisition_id) WHERE status IN ({quoted(OPEN)})"
    )
    op.execute(
        "CREATE INDEX ix_job_rubrics_approval_id ON app.job_rubrics (approval_id) "
        "WHERE approval_id IS NOT NULL"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `job_rubrics_select`."""
    return f"{table.split('.')[1]}_{command.lower()}"


def create_policy(table: str, command: str, condition: str) -> str:
    """Return the CREATE POLICY statement for one cell of the access table."""
    clauses = {
        "SELECT": f"USING ({condition})",
        "DELETE": f"USING ({condition})",
        "INSERT": f"WITH CHECK ({condition})",
        "UPDATE": f"USING ({condition}) WITH CHECK ({condition})",
    }
    return (
        f"CREATE POLICY {policy_name(table, command)} ON {table} "
        f"FOR {command} TO verve_app {clauses[command]}"
    )


def set_check(table: str, name: str, condition: str) -> None:
    """Replace the CHECK constraint `name` of `table` with one on `condition`."""
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})"
    )


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
