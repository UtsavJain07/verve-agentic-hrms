"""MCP activity and the audit token: who called what over MCP, and which token made a change.

The audit part: `audit.audit_log` gains `token_id`, the personal access token an MCP client
used, set only on the `mcp` channel (a CHECK), without a foreign key, since the audit log outlives
every token. The app role may insert it like the other columns it owns. The canonical form the
hash chain is computed over (`audit.canonical`, revision 0004) adds a `token_id` key only when the
row has one, so every row written before keeps its canonical text and its hash, and
`/audit/verify` keeps passing. The downgrade restores 0004's form and drops the column, and
refuses while any row carries a token: dropping it would break those rows' hashes.

The activity part: `ai.mcp_calls`, one row per authenticated MCP request (the token, its person,
the method and its target, how it ended, the change it proposed or settled, how long it took, the
protocol revision and the client's name; never arguments or results), kept 30 days. It is
append-only like the model ledger: a person reads and adds their own rows, the system reads and
adds every row and is the only one that deletes (retention), and nobody updates one. Questions
asked of the analytics views over MCP are logged on their own channel, `mcp`.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0037"
down_revision: str | Sequence[str] | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- The audit token ----------------------------------------------------------------------------

# Revision 0004's canonical form, repeated here (a revision is a frozen copy): every column except
# the chain's own, as JSON, keys ordered by jsonb, the instant in UTC.
CANONICAL_BEFORE = """
CREATE OR REPLACE FUNCTION audit.canonical(r audit.audit_log) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, audit
AS $$
    SELECT jsonb_build_object(
        'seq', r.seq,
        'at', r.at AT TIME ZONE 'UTC',
        'actor_user_id', r.actor_user_id,
        'channel', r.channel,
        'action', r.action,
        'entity_type', r.entity_type,
        'entity_id', r.entity_id,
        'before', r.before,
        'after', r.after,
        'request_id', r.request_id,
        'run_id', r.run_id
    )::text
$$
"""

# The same object, with the token's key only when there is a token: a row without one renders
# exactly as before.
CANONICAL_AFTER = """
CREATE OR REPLACE FUNCTION audit.canonical(r audit.audit_log) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, audit
AS $$
    SELECT (
        jsonb_build_object(
            'seq', r.seq,
            'at', r.at AT TIME ZONE 'UTC',
            'actor_user_id', r.actor_user_id,
            'channel', r.channel,
            'action', r.action,
            'entity_type', r.entity_type,
            'entity_id', r.entity_id,
            'before', r.before,
            'after', r.after,
            'request_id', r.request_id,
            'run_id', r.run_id
        )
        || CASE
            WHEN r.token_id IS NULL THEN '{}'::jsonb
            ELSE jsonb_build_object('token_id', r.token_id)
        END
    )::text
$$
"""

REFUSE_WHILE_TOKENS = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM audit.audit_log WHERE token_id IS NOT NULL) THEN
        RAISE EXCEPTION 'some audit rows carry a token id, which their hashes cover';
    END IF;
END
$$
"""


def upgrade_audit_token() -> None:
    """Add `audit_log.token_id`, let the app insert it, and hash it when present."""
    op.execute(
        "ALTER TABLE audit.audit_log ADD COLUMN token_id uuid, "
        "ADD CONSTRAINT ck_audit_log_token_id CHECK (token_id IS NULL OR channel = 'mcp')"
    )
    op.execute("GRANT INSERT (token_id) ON audit.audit_log TO verve_app")
    op.execute(CANONICAL_AFTER)


def downgrade_audit_token() -> None:
    """Refuse while a row has a token; else restore 0004's canonical form and drop the column."""
    op.execute(REFUSE_WHILE_TOKENS)
    op.execute(CANONICAL_BEFORE)
    # Dropping the column drops its CHECK and the app's privilege on it too.
    op.execute("ALTER TABLE audit.audit_log DROP COLUMN token_id")


# --- MCP activity -------------------------------------------------------------------------------

METHODS = (
    "server/discover",
    "initialize",
    "ping",
    "tools/list",
    "tools/call",
    "resources/list",
    "resources/templates/list",
    "resources/read",
    "prompts/list",
    "prompts/get",
    "other",
)
STATUSES = (
    "ok",
    "error",
    "denied",
    "refused",
    "input_required",
    "approval_pending",
    "rate_limited",
)
TARGET_MAX = 120
ERROR_CODE_MAX = 60
PROTOCOL_MAX = 20
CLIENT_NAME_MAX = 100
CHANNELS_BEFORE = ("ui", "agent", "eval")
CHANNELS_AFTER = (*CHANNELS_BEFORE, "mcp")

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ROLE = "(SELECT app.current_app_role())"
SYSTEM = f"{ROLE} IN ('system')"
OWN = f"user_id = {UID}"

# (table, command, condition).
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.mcp_calls", "SELECT", f"{OWN} OR {SYSTEM}"),
    ("ai.mcp_calls", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("ai.mcp_calls", "DELETE", SYSTEM),
)


def upgrade_mcp_activity() -> None:
    """Create the activity log, its policies and privileges; widen the analytics channels."""
    create_mcp_calls()
    op.execute("ALTER TABLE ai.mcp_calls ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON ai.mcp_calls FROM verve_app")
    set_check(
        "ai.analytics_queries",
        "ck_analytics_queries_channel",
        f"channel IN ({quoted(CHANNELS_AFTER)})",
    )


def downgrade_mcp_activity() -> None:
    """Forget the questions asked over MCP, narrow the channels and drop the activity log."""
    op.execute("DELETE FROM ai.analytics_queries WHERE channel = 'mcp'")
    set_check(
        "ai.analytics_queries",
        "ck_analytics_queries_channel",
        f"channel IN ({quoted(CHANNELS_BEFORE)})",
    )
    op.execute("DROP TABLE ai.mcp_calls")


def create_mcp_calls() -> None:
    """Create the activity log and the indexes that list it by token, by person and by age."""
    op.execute(
        f"""
        CREATE TABLE ai.mcp_calls (
            id uuid NOT NULL DEFAULT uuidv7(),
            at timestamptz NOT NULL,
            token_id uuid NOT NULL,
            user_id uuid NOT NULL,
            request_id text NOT NULL,
            method text NOT NULL,
            target text,
            status text NOT NULL,
            error_code text,
            action_id uuid,
            latency_ms integer NOT NULL,
            protocol_version text NOT NULL,
            client_name text,
            guard_flagged boolean NOT NULL DEFAULT false,
            CONSTRAINT pk_mcp_calls PRIMARY KEY (id),
            CONSTRAINT fk_mcp_calls_token_id_personal_access_tokens
                FOREIGN KEY (token_id) REFERENCES app.personal_access_tokens (id),
            CONSTRAINT fk_mcp_calls_user_id_users FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_mcp_calls_method CHECK (method IN ({quoted(METHODS)})),
            -- A tool or prompt name, or a resource URI's template: never an argument.
            CONSTRAINT ck_mcp_calls_target CHECK (
                target IS NULL
                OR (char_length(target) <= {TARGET_MAX} AND target ~ '^[a-z0-9_./:{{}}-]+$')
            ),
            CONSTRAINT ck_mcp_calls_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_mcp_calls_error_code CHECK (char_length(error_code) <= {ERROR_CODE_MAX}),
            CONSTRAINT ck_mcp_calls_latency_ms CHECK (latency_ms >= 0),
            CONSTRAINT ck_mcp_calls_protocol_version
                CHECK (char_length(protocol_version) <= {PROTOCOL_MAX}),
            CONSTRAINT ck_mcp_calls_client_name
                CHECK (char_length(client_name) <= {CLIENT_NAME_MAX})
        )
        """
    )
    op.execute("CREATE INDEX ix_mcp_calls_token_id_at ON ai.mcp_calls (token_id, at DESC)")
    op.execute("CREATE INDEX ix_mcp_calls_user_id_at ON ai.mcp_calls (user_id, at DESC)")
    op.execute("CREATE INDEX ix_mcp_calls_at ON ai.mcp_calls (at)")


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `mcp_calls_select`."""
    return f"{table.split('.')[1]}_{command.lower()}"


def create_policy(table: str, command: str, condition: str) -> str:
    """Return the CREATE POLICY statement for one cell of the access table."""
    clauses = {
        "SELECT": f"USING ({condition})",
        "DELETE": f"USING ({condition})",
        "INSERT": f"WITH CHECK ({condition})",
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


# --- The revision -------------------------------------------------------------------------------


def upgrade() -> None:
    """Add the audit token, then the activity log."""
    upgrade_audit_token()
    upgrade_mcp_activity()


def downgrade() -> None:
    """Remove the activity log, then the audit token."""
    downgrade_mcp_activity()
    downgrade_audit_token()
