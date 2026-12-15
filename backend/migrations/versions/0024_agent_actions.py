"""The actions the assistant proposes, and their approvals.

`ai.agent_actions` holds every change the assistant proposes for its asker: the write tool and its
arguments (and the asker's edited ones), the preview the asker decides on with its digest, the
risk, where it stands, who decided it, where and when, and how executing it ended. An action's id
is derived from its run, its task and its number, so staging the same proposals again writes the
same rows, and its reference (`<run_id>:<action_id>`) is what the record it creates carries, so it
is never created twice. Only the asker decides their own proposals, which a CHECK holds as well.

Each proposal also waits in the asker's own approvals inbox, so the approvals table widens: a new
subject (`agent_action`), kind (`agent_action`) and approver rule (`requester`), where the
approver is the asker, the one case where someone confirms their own request (only for this kind,
and only by its asker). Its read policy narrows: HR and admins keep every business approval but no
longer see other people's proposals.

Row-level security, one policy per cell as in the earlier revisions: the asker and the system read
and write their actions, admins read all of them, only the system deletes one. The app role may
change only the columns a decision, a preview recomputed at decision time and an execution move.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOOLS = ("request_leave", "cancel_leave_request", "request_regularisation", "decide_approval")
RISKS = ("low", "medium", "high")
STATUSES = ("proposed", "approved", "rejected", "expired", "cancelled", "executed", "failed")
# The statuses of an action someone decided.
DECIDED = ("approved", "rejected", "executed", "failed")
CHANNELS = ("chat", "inbox")
SUMMARY_MAX = 300
NOTE_MAX = 500
TASK_ID_MAX = 20
ERROR_CODE_MAX = 60
# Updatable by the app role: a decision, a preview recomputed when it is taken, an execution.
UPDATABLE = (
    "status",
    "edited_args",
    "preview",
    "preview_sha256",
    "decided_via",
    "decided_by",
    "decided_at",
    "decision_note",
    "approval_id",
    "result",
    "error_code",
    "executed_at",
    "updated_at",
    "version",
)

EARLIER_SUBJECTS = ("leave_request", "regularisation", "payroll_run", "bank_change", "requisition")
NEW_SUBJECTS = ("agent_action",)
EARLIER_KINDS = ("business",)
NEW_KINDS = ("agent_action",)
EARLIER_RULES = ("manager", "skip_level", "hr")
NEW_RULES = ("requester",)

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
OWN = f"user_id = {UID}"
PEOPLE_ADMINS = role_in("hr", "admin", "system")

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.agent_actions", "SELECT", f"{OWN} OR {role_in('admin')} OR {SYSTEM}"),
    ("ai.agent_actions", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("ai.agent_actions", "UPDATE", f"{OWN} OR {SYSTEM}"),
    ("ai.agent_actions", "DELETE", SYSTEM),
)
# The approvals' read policy before and after: HR and admins keep every business approval, and
# a proposal is seen only by its asker (and the system).
APPROVALS_SELECT_BEFORE = f"requested_by = {ME} OR approver_id = {ME} OR {PEOPLE_ADMINS}"
APPROVALS_SELECT_AFTER = (
    f"requested_by = {ME} OR approver_id = {ME} "
    f"OR (kind = 'business' AND {role_in('hr', 'admin')}) OR {SYSTEM}"
)
NOT_OWN_APPROVER_BEFORE = "approver_id <> requested_by"
# The asker confirms the assistant's proposals for them; nobody decides another request of theirs.
NOT_OWN_APPROVER_AFTER = "approver_id <> requested_by OR kind = 'agent_action'"
# A proposal is always of its own kind and subject, and waits for its asker alone.
AGENT_ACTION_APPROVAL = (
    "(kind = 'agent_action') = (subject_type = 'agent_action') "
    "AND (kind <> 'agent_action' OR (approver_rule = 'requester' AND approver_id = requested_by))"
)


def upgrade() -> None:
    """Widen the approvals, then create the actions, their policies and privileges."""
    widen_approvals()
    create_agent_actions()
    op.execute("ALTER TABLE ai.agent_actions ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON ai.agent_actions FROM verve_app")
    op.execute(f"GRANT UPDATE ({', '.join(UPDATABLE)}) ON ai.agent_actions TO verve_app")


def downgrade() -> None:
    """Drop the actions and their approvals, then narrow the approvals again."""
    op.execute("DROP TABLE ai.agent_actions")
    op.execute(f"DELETE FROM app.approvals WHERE kind IN ({quoted(NEW_KINDS)})")  # noqa: S608
    op.execute("ALTER TABLE app.approvals DROP CONSTRAINT ck_approvals_agent_action")
    replace_policy("app.approvals", "SELECT", APPROVALS_SELECT_BEFORE)
    set_check("app.approvals", "ck_approvals_not_own_approver", NOT_OWN_APPROVER_BEFORE)
    set_check(
        "app.approvals",
        "ck_approvals_approver_rule",
        f"approver_rule IN ({quoted(EARLIER_RULES)})",
    )
    set_check("app.approvals", "ck_approvals_kind", f"kind IN ({quoted(EARLIER_KINDS)})")
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS)})",
    )


def widen_approvals() -> None:
    """Let an approval hold a proposal: its subject, kind, rule, approver and read policy."""
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS + NEW_SUBJECTS)})",
    )
    set_check(
        "app.approvals", "ck_approvals_kind", f"kind IN ({quoted(EARLIER_KINDS + NEW_KINDS)})"
    )
    set_check(
        "app.approvals",
        "ck_approvals_approver_rule",
        f"approver_rule IN ({quoted(EARLIER_RULES + NEW_RULES)})",
    )
    set_check("app.approvals", "ck_approvals_not_own_approver", NOT_OWN_APPROVER_AFTER)
    op.execute(
        "ALTER TABLE app.approvals ADD CONSTRAINT ck_approvals_agent_action "
        f"CHECK ({AGENT_ACTION_APPROVAL})"
    )
    replace_policy("app.approvals", "SELECT", APPROVALS_SELECT_AFTER)


def create_agent_actions() -> None:
    """Create the proposed actions and the indexes that read them by run and for expiry."""
    op.execute(
        f"""
        CREATE TABLE ai.agent_actions (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id uuid NOT NULL,
            user_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            ordinal smallint NOT NULL,
            task_id text NOT NULL,
            tool text NOT NULL,
            args jsonb NOT NULL,
            edited_args jsonb,
            preview jsonb NOT NULL,
            preview_sha256 char(64) NOT NULL,
            risk text NOT NULL,
            summary text NOT NULL,
            status text NOT NULL,
            decided_via text,
            decided_by uuid,
            decided_at timestamptz,
            decision_note text,
            approval_id uuid,
            action_ref text NOT NULL,
            result jsonb,
            error_code text,
            executed_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_agent_actions PRIMARY KEY (id),
            CONSTRAINT fk_agent_actions_run_id_agent_runs
                FOREIGN KEY (run_id) REFERENCES ai.agent_runs (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_actions_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT fk_agent_actions_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_agent_actions_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES app.users (id),
            CONSTRAINT fk_agent_actions_approval_id_approvals
                FOREIGN KEY (approval_id) REFERENCES app.approvals (id),
            CONSTRAINT uq_agent_actions_run_id_ordinal UNIQUE (run_id, ordinal),
            CONSTRAINT uq_agent_actions_action_ref UNIQUE (action_ref),
            CONSTRAINT ck_agent_actions_ordinal CHECK (ordinal >= 1),
            CONSTRAINT ck_agent_actions_task_id
                CHECK (char_length(task_id) BETWEEN 1 AND {TASK_ID_MAX}),
            CONSTRAINT ck_agent_actions_tool CHECK (tool IN ({quoted(TOOLS)})),
            CONSTRAINT ck_agent_actions_args CHECK (jsonb_typeof(args) = 'object'),
            CONSTRAINT ck_agent_actions_edited_args CHECK (jsonb_typeof(edited_args) = 'object'),
            CONSTRAINT ck_agent_actions_preview CHECK (jsonb_typeof(preview) = 'object'),
            CONSTRAINT ck_agent_actions_preview_sha256
                CHECK (preview_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_agent_actions_risk CHECK (risk IN ({quoted(RISKS)})),
            CONSTRAINT ck_agent_actions_summary
                CHECK (char_length(summary) BETWEEN 1 AND {SUMMARY_MAX}),
            CONSTRAINT ck_agent_actions_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_agent_actions_decided_via CHECK (decided_via IN ({quoted(CHANNELS)})),
            CONSTRAINT ck_agent_actions_decision_note
                CHECK (char_length(decision_note) <= {NOTE_MAX}),
            CONSTRAINT ck_agent_actions_action_ref
                CHECK (action_ref ~ '^[0-9a-f-]{{36}}:[0-9a-f-]{{36}}$'),
            CONSTRAINT ck_agent_actions_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            -- Who decided, where and when: set exactly once someone decided.
            CONSTRAINT ck_agent_actions_decided CHECK (
                CASE WHEN status IN ({quoted(DECIDED)})
                    THEN decided_via IS NOT NULL AND decided_by IS NOT NULL
                        AND decided_at IS NOT NULL
                    ELSE decided_via IS NULL AND decided_by IS NULL AND decided_at IS NULL
                        AND decision_note IS NULL
                END
            ),
            -- Only the run's asker decides its proposals.
            CONSTRAINT ck_agent_actions_self CHECK (decided_by = user_id),
            CONSTRAINT ck_agent_actions_executed
                CHECK ((executed_at IS NOT NULL) = (status = 'executed')),
            -- An executed action keeps its result; only an execution leaves one.
            CONSTRAINT ck_agent_actions_result CHECK (
                (status <> 'executed' OR result IS NOT NULL)
                AND (result IS NULL OR status IN ('executed', 'failed'))
            ),
            CONSTRAINT ck_agent_actions_result_object CHECK (jsonb_typeof(result) = 'object'),
            CONSTRAINT ck_agent_actions_error
                CHECK ((error_code IS NOT NULL) = (status = 'failed'))
        )
        """
    )
    # The hourly expiry reads the oldest proposals still waiting.
    op.execute(
        "CREATE INDEX ix_agent_actions_status_created_at_proposed "
        "ON ai.agent_actions (status, created_at) WHERE status = 'proposed'"
    )
    op.execute(
        "CREATE INDEX ix_agent_actions_approval_id ON ai.agent_actions (approval_id) "
        "WHERE approval_id IS NOT NULL"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `agent_actions_select`."""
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


def replace_policy(table: str, command: str, condition: str) -> None:
    """Drop one cell's policy and create it again with a new condition."""
    op.execute(f"DROP POLICY {policy_name(table, command)} ON {table}")
    op.execute(create_policy(table, command, condition))


def set_check(table: str, name: str, condition: str) -> None:
    """Replace the CHECK constraint `name` of `table` with one on `condition`."""
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})"
    )


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
