"""MCP actions: the changes an MCP client proposes, waiting for the person's confirmation.

`ai.mcp_actions` holds every change an MCP client proposes with a person's access token: the
write tool, its arguments and their digest, the preview the person decides on with its digest,
the risk, where it stands, how the decision was asked for (the client's form or the inbox) and
how it was given, and how executing it ended. A proposal waits 15 minutes at most. Its reference
(`<token_id>:<action_id>`) is what the record it creates carries, so it is never created twice.

A proposal the client cannot show a form for waits in its person's own approvals inbox, so the
approvals widen: a new subject (`mcp_action`), of the kind the assistant's proposals have
(`agent_action`, rule `requester`), which only its person decides. The existing read policy and
the "nobody decides their own request" rule already cover that kind.

Row-level security, one policy per cell as in the earlier revisions: the person and the system
read and write their actions, admins read all of them, only the system deletes one. The app role
may change only the columns a decision, a preview recomputed at decision time and an execution
move.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0038"
down_revision: str | Sequence[str] | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOOLS = ("request_leave", "cancel_leave_request", "request_regularisation", "decide_approval")
RISKS = ("low", "medium", "high")
STATUSES = ("proposed", "approved", "rejected", "expired", "executed", "failed")
# The statuses of an action its person decided (a failure always follows an approval).
DECIDED = ("approved", "rejected", "executed", "failed")
CHANNELS = ("elicitation", "inbox")
SUMMARY_MAX = 300
NOTE_MAX = 500
ERROR_CODE_MAX = 60
LONGEST_WAIT = "15 minutes"
# Updatable by the app role: a decision, a preview recomputed when it is taken, an execution.
UPDATABLE = (
    "status",
    "asked_via",
    "decided_via",
    "decided_at",
    "decision_note",
    "approval_id",
    "preview",
    "preview_sha256",
    "result",
    "error_code",
    "executed_at",
    "updated_at",
    "version",
)

EARLIER_SUBJECTS = (
    "leave_request",
    "regularisation",
    "payroll_run",
    "bank_change",
    "requisition",
    "agent_action",
    "rubric",
)
NEW_SUBJECTS = ("mcp_action",)
# A proposal, the assistant's or an MCP client's, is of its own kind, and waits for its asker.
AGENT_ACTION_BEFORE = (
    "(kind = 'agent_action') = (subject_type = 'agent_action') "
    "AND (kind <> 'agent_action' OR (approver_rule = 'requester' AND approver_id = requested_by))"
)
AGENT_ACTION_AFTER = (
    "(kind = 'agent_action') = (subject_type IN ('agent_action', 'mcp_action')) "
    "AND (kind <> 'agent_action' OR (approver_rule = 'requester' AND approver_id = requested_by))"
)

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
OWN = f"user_id = {UID}"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.mcp_actions", "SELECT", f"{OWN} OR {role_in('admin')} OR {SYSTEM}"),
    ("ai.mcp_actions", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("ai.mcp_actions", "UPDATE", f"{OWN} OR {SYSTEM}"),
    ("ai.mcp_actions", "DELETE", SYSTEM),
)


def upgrade() -> None:
    """Widen the approvals, then create the actions, their policies and privileges."""
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS + NEW_SUBJECTS)})",
    )
    set_check("app.approvals", "ck_approvals_agent_action", AGENT_ACTION_AFTER)
    create_mcp_actions()
    op.execute("ALTER TABLE ai.mcp_actions ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON ai.mcp_actions FROM verve_app")
    op.execute(f"GRANT UPDATE ({', '.join(UPDATABLE)}) ON ai.mcp_actions TO verve_app")


def downgrade() -> None:
    """Drop the actions and their approvals, then narrow the approvals again."""
    op.execute("DROP TABLE ai.mcp_actions")
    op.execute(
        f"DELETE FROM app.approvals WHERE subject_type IN ({quoted(NEW_SUBJECTS)})"  # noqa: S608
    )
    set_check("app.approvals", "ck_approvals_agent_action", AGENT_ACTION_BEFORE)
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS)})",
    )


def create_mcp_actions() -> None:
    """Create the actions and the indexes that list them, expire them and recover them."""
    op.execute(
        f"""
        CREATE TABLE ai.mcp_actions (
            id uuid NOT NULL DEFAULT uuidv7(),
            token_id uuid NOT NULL,
            user_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            call_id uuid NOT NULL,
            tool text NOT NULL,
            args jsonb NOT NULL,
            args_sha256 text NOT NULL,
            preview jsonb NOT NULL,
            preview_sha256 text NOT NULL,
            risk text NOT NULL,
            summary text NOT NULL,
            status text NOT NULL,
            asked_via text NOT NULL,
            decided_via text,
            decided_at timestamptz,
            decision_note text,
            approval_id uuid,
            expires_at timestamptz NOT NULL,
            action_ref text NOT NULL,
            result jsonb,
            error_code text,
            executed_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_mcp_actions PRIMARY KEY (id),
            CONSTRAINT fk_mcp_actions_token_id_personal_access_tokens
                FOREIGN KEY (token_id) REFERENCES app.personal_access_tokens (id),
            CONSTRAINT fk_mcp_actions_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT fk_mcp_actions_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_mcp_actions_approval_id_approvals
                FOREIGN KEY (approval_id) REFERENCES app.approvals (id),
            CONSTRAINT uq_mcp_actions_action_ref UNIQUE (action_ref),
            CONSTRAINT ck_mcp_actions_tool CHECK (tool IN ({quoted(TOOLS)})),
            CONSTRAINT ck_mcp_actions_args CHECK (jsonb_typeof(args) = 'object'),
            CONSTRAINT ck_mcp_actions_args_sha256 CHECK (args_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_mcp_actions_preview CHECK (jsonb_typeof(preview) = 'object'),
            CONSTRAINT ck_mcp_actions_preview_sha256
                CHECK (preview_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_mcp_actions_risk CHECK (risk IN ({quoted(RISKS)})),
            CONSTRAINT ck_mcp_actions_summary
                CHECK (char_length(summary) BETWEEN 1 AND {SUMMARY_MAX}),
            CONSTRAINT ck_mcp_actions_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_mcp_actions_asked_via CHECK (asked_via IN ({quoted(CHANNELS)})),
            CONSTRAINT ck_mcp_actions_decided_via CHECK (decided_via IN ({quoted(CHANNELS)})),
            CONSTRAINT ck_mcp_actions_decision_note
                CHECK (char_length(decision_note) <= {NOTE_MAX}),
            CONSTRAINT ck_mcp_actions_expires_at CHECK (
                expires_at > created_at AND expires_at <= created_at + interval '{LONGEST_WAIT}'
            ),
            CONSTRAINT ck_mcp_actions_action_ref
                CHECK (action_ref ~ '^[0-9a-f-]{{36}}:[0-9a-f-]{{36}}$'),
            CONSTRAINT ck_mcp_actions_result CHECK (jsonb_typeof(result) = 'object'),
            CONSTRAINT ck_mcp_actions_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            -- Where and when it was decided: set exactly once its person decided.
            CONSTRAINT ck_mcp_actions_decided CHECK (
                (status IN ({quoted(DECIDED)}))
                = (decided_at IS NOT NULL AND decided_via IS NOT NULL)
            ),
            CONSTRAINT ck_mcp_actions_executed
                CHECK ((status = 'executed') = (executed_at IS NOT NULL)),
            CONSTRAINT ck_mcp_actions_error CHECK ((error_code IS NOT NULL) = (status = 'failed')),
            -- Only a decision asked in the inbox has an approval.
            CONSTRAINT ck_mcp_actions_inbox CHECK (approval_id IS NULL OR asked_via = 'inbox')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_mcp_actions_user_id_created_at "
        "ON ai.mcp_actions (user_id, created_at DESC)"
    )
    # The expiry job reads the proposals still waiting, oldest deadline first.
    op.execute(
        "CREATE INDEX ix_mcp_actions_expires_at_proposed ON ai.mcp_actions (expires_at) "
        "WHERE status = 'proposed'"
    )
    # Recovery reads the approved actions a crash left unexecuted.
    op.execute(
        "CREATE INDEX ix_mcp_actions_updated_at_approved ON ai.mcp_actions (updated_at) "
        "WHERE status = 'approved'"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `mcp_actions_select`."""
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
