"""Guardrail events: one row each time a guardrail flags, refuses or withholds something.

This revision adds `ai.guardrail_events`, append-only: when it happened, where (Vera's chat, a
policy answer, an MCP call, an analytics question), which check spoke, what was done, what
decided (the heuristics, a model's score, the rules), the model's score when there is one, a
short reason, and the ids it concerns (the person, the run, the MCP call, the token, the HTTP
request). It never holds the text the check read. Runs and MCP calls are pruned sooner than
these rows (kept 90 days), so their ids carry no foreign key.

Row-level security, one policy per cell as in the earlier revisions: HR, admins and the system
read every event (no one else reads any); a person's own work and the system write them; only
the system deletes (retention); nobody changes an event once written (UPDATE is revoked).

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039"
down_revision: str | Sequence[str] | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANNELS = ("chat", "policy_answer", "mcp", "analytics")
CHECKS = (
    "input",
    "numbers",
    "citations",
    "scope",
    "support",
    "leakage",
    "secrets",
    "tool_scope",
    "safety",
)
ACTIONS = ("flag", "regenerate", "fallback", "block")
SOURCES = ("heuristics", "model", "rules")
DETAIL_MAX = 300
REQUEST_ID_MAX = 64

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
QUALITY = role_in("hr", "admin")

# (table, command, condition). There is no UPDATE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.guardrail_events", "SELECT", f"{QUALITY} OR {SYSTEM}"),
    ("ai.guardrail_events", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("ai.guardrail_events", "DELETE", SYSTEM),
)


def upgrade() -> None:
    """Create the guardrail events, their policies and the narrowed privileges."""
    create_guardrail_events()
    op.execute("ALTER TABLE ai.guardrail_events ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON ai.guardrail_events FROM verve_app")


def downgrade() -> None:
    """Drop the guardrail events; their policies and privileges go with them."""
    op.execute("DROP TABLE ai.guardrail_events")


def create_guardrail_events() -> None:
    """Create the events and the indexes that list them newest first, by check and by run."""
    op.execute(
        f"""
        CREATE TABLE ai.guardrail_events (
            id uuid NOT NULL DEFAULT uuidv7(),
            at timestamptz NOT NULL,
            channel text NOT NULL,
            "check" text NOT NULL,
            action text NOT NULL,
            source text NOT NULL,
            score numeric(5,4),
            detail text NOT NULL,
            user_id uuid,
            run_id uuid,
            mcp_call_id uuid,
            token_id uuid,
            request_id text,
            CONSTRAINT pk_guardrail_events PRIMARY KEY (id),
            CONSTRAINT fk_guardrail_events_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_guardrail_events_channel CHECK (channel IN ({quoted(CHANNELS)})),
            CONSTRAINT ck_guardrail_events_check CHECK ("check" IN ({quoted(CHECKS)})),
            CONSTRAINT ck_guardrail_events_action CHECK (action IN ({quoted(ACTIONS)})),
            CONSTRAINT ck_guardrail_events_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_guardrail_events_score CHECK (score IS NULL OR score BETWEEN 0 AND 1),
            -- The check's reasons, never the text it read.
            CONSTRAINT ck_guardrail_events_detail CHECK (char_length(detail) <= {DETAIL_MAX}),
            CONSTRAINT ck_guardrail_events_request_id
                CHECK (char_length(request_id) BETWEEN 1 AND {REQUEST_ID_MAX})
        )
        """
    )
    op.execute("CREATE INDEX ix_guardrail_events_at ON ai.guardrail_events (at DESC)")
    op.execute(
        'CREATE INDEX ix_guardrail_events_check_at ON ai.guardrail_events ("check", at DESC)'
    )
    op.execute("CREATE INDEX ix_guardrail_events_run_id ON ai.guardrail_events (run_id)")


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `guardrail_events_select`."""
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


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
