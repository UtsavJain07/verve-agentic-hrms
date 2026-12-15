"""The assistant's conversations and runs.

`ai.agent_threads` holds a person's conversations with the assistant, each with a summary of its
turns written without a model call. `ai.agent_runs` holds one row per turn: its message, the page
it was asked on, the router's decision, what it may spend and what it spent, where it stands, and
the lease of the API process that executes it (`owner_id`, `lease_expires_at`, set from real time,
never from the business clock). A conversation has at most one open run at a time. A replay of a
run is a run of its own, in a conversation of its own, that names its source and the checkpoint it
starts from. `ai.agent_messages` holds the two messages of a turn (the asker's and the answer's
released sentences), `ai.agent_events` every event a run streams, numbered from 1 within the run,
and `ai.agent_feedback` the asker's word on a finished run. Deleting a conversation removes its
runs, and deleting a run its messages, events and feedback.

Row-level security, one policy per cell as in the earlier revisions; every row carries the
asker's `user_id`, so each policy is a test of a column:
- the asker and the system read and write their conversations, runs, messages and events; admins
  read every one of them; nobody else reads another person's;
- only the system deletes a run, a message or an event (a conversation's owner deletes the
  conversation, and the rest goes with it); messages and events are never changed;
- feedback is the asker's to give and change; HR and admins read all of it.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUN_STATUSES = (
    "queued",
    "running",
    "waiting_approval",
    "completed",
    "failed",
    "interrupted",
    "cancelled",
)
OPEN_STATUSES = ("queued", "running", "waiting_approval", "interrupted")
ENDED_STATUSES = ("completed", "failed", "cancelled")
OUTCOMES = ("answered", "executed", "rejected", "partial", "degraded", "refused", "expired")
EVENT_TYPES = (
    "run.queued",
    "run.started",
    "run.interrupted",
    "node.started",
    "node.completed",
    "tool.called",
    "tool.returned",
    "citation",
    "answer.delta",
    "guard.flagged",
    "approval.required",
    "action.executed",
    "run.completed",
    "run.failed",
    "run.cancelled",
    "chart",
    "degraded",
    "feedback.recorded",
)
CHAT_ROLES = ("user", "assistant")
RATINGS = ("up", "down")
FEEDBACK_TAGS = ("wrong", "incomplete", "not_cited", "too_slow", "unsafe", "other")
TITLE_MAX = 120
SUMMARY_MAX = 4000
MESSAGE_MAX = 1000
ANSWER_MAX = 8000
OWNER_ID_MAX = 120
ERROR_CODE_MAX = 60
FORKED_FROM_MAX = 200
COMMENT_MAX = 500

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
OWN_OR_SYSTEM = f"{OWN} OR {SYSTEM}"
OWN_ADMIN_OR_SYSTEM = f"{OWN} OR {role_in('admin')} OR {SYSTEM}"
# The holders of `ai.quality.read`.
OWN_QUALITY_OR_SYSTEM = f"{OWN} OR {role_in('hr', 'admin')} OR {SYSTEM}"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. A command
# without a policy is denied.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.agent_threads", "SELECT", OWN_ADMIN_OR_SYSTEM),
    ("ai.agent_threads", "INSERT", OWN_OR_SYSTEM),
    ("ai.agent_threads", "UPDATE", OWN_OR_SYSTEM),
    ("ai.agent_threads", "DELETE", OWN_OR_SYSTEM),
    ("ai.agent_runs", "SELECT", OWN_ADMIN_OR_SYSTEM),
    ("ai.agent_runs", "INSERT", OWN_OR_SYSTEM),
    ("ai.agent_runs", "UPDATE", OWN_OR_SYSTEM),
    ("ai.agent_runs", "DELETE", SYSTEM),
    ("ai.agent_messages", "SELECT", OWN_ADMIN_OR_SYSTEM),
    ("ai.agent_messages", "INSERT", OWN_OR_SYSTEM),
    ("ai.agent_messages", "DELETE", SYSTEM),
    ("ai.agent_events", "SELECT", OWN_ADMIN_OR_SYSTEM),
    ("ai.agent_events", "INSERT", OWN_OR_SYSTEM),
    ("ai.agent_events", "DELETE", SYSTEM),
    ("ai.agent_feedback", "SELECT", OWN_QUALITY_OR_SYSTEM),
    ("ai.agent_feedback", "INSERT", OWN),
    ("ai.agent_feedback", "UPDATE", OWN),
    ("ai.agent_feedback", "DELETE", SYSTEM),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))
# Written once, never changed.
NEVER_UPDATED = ("ai.agent_messages", "ai.agent_events")


def upgrade() -> None:
    """Create the tables, their policies and the narrowed privileges."""
    create_threads_and_runs()
    create_messages_and_events()
    create_feedback()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute(f"REVOKE UPDATE ON {', '.join(NEVER_UPDATED)} FROM verve_app")


def downgrade() -> None:
    """Drop the tables; their policies and privileges go with them."""
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")


def create_threads_and_runs() -> None:
    """Create the conversations and their runs."""
    op.execute(
        f"""
        CREATE TABLE ai.agent_threads (
            id uuid NOT NULL DEFAULT uuidv7(),
            user_id uuid NOT NULL,
            title text NOT NULL,
            summary text NOT NULL DEFAULT '',
            summary_runs integer NOT NULL DEFAULT 0,
            last_run_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_agent_threads PRIMARY KEY (id),
            CONSTRAINT fk_agent_threads_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_agent_threads_title
                CHECK (char_length(title) BETWEEN 1 AND {TITLE_MAX}),
            CONSTRAINT ck_agent_threads_summary CHECK (char_length(summary) <= {SUMMARY_MAX}),
            CONSTRAINT ck_agent_threads_summary_runs CHECK (summary_runs >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_agent_threads_user_id_updated_at "
        "ON ai.agent_threads (user_id, updated_at DESC)"
    )
    op.execute(
        f"""
        CREATE TABLE ai.agent_runs (
            id uuid NOT NULL DEFAULT uuidv7(),
            thread_id uuid NOT NULL,
            user_id uuid NOT NULL,
            status text NOT NULL,
            outcome text,
            message text NOT NULL,
            page_context jsonb,
            route jsonb,
            budget jsonb NOT NULL,
            usage jsonb NOT NULL DEFAULT '{{}}',
            active_ms integer NOT NULL DEFAULT 0,
            owner_id text,
            lease_expires_at timestamptz,
            queued_at timestamptz NOT NULL,
            started_at timestamptz,
            ended_at timestamptz,
            last_seq integer NOT NULL DEFAULT 0,
            cancel_requested boolean NOT NULL DEFAULT false,
            error_code text,
            sandbox_of uuid,
            forked_from text,{ENTITY_COLUMNS},
            CONSTRAINT pk_agent_runs PRIMARY KEY (id),
            CONSTRAINT fk_agent_runs_thread_id_agent_threads
                FOREIGN KEY (thread_id) REFERENCES ai.agent_threads (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_runs_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            -- A replay goes with the run it replays.
            CONSTRAINT fk_agent_runs_sandbox_of_agent_runs
                FOREIGN KEY (sandbox_of) REFERENCES ai.agent_runs (id) ON DELETE CASCADE,
            CONSTRAINT ck_agent_runs_status CHECK (status IN ({quoted(RUN_STATUSES)})),
            CONSTRAINT ck_agent_runs_outcome_value CHECK (outcome IN ({quoted(OUTCOMES)})),
            CONSTRAINT ck_agent_runs_message
                CHECK (char_length(message) BETWEEN 1 AND {MESSAGE_MAX}),
            CONSTRAINT ck_agent_runs_page_context CHECK (jsonb_typeof(page_context) = 'object'),
            CONSTRAINT ck_agent_runs_route CHECK (jsonb_typeof(route) = 'object'),
            CONSTRAINT ck_agent_runs_budget CHECK (jsonb_typeof(budget) = 'object'),
            CONSTRAINT ck_agent_runs_usage CHECK (jsonb_typeof(usage) = 'object'),
            CONSTRAINT ck_agent_runs_active_ms CHECK (active_ms >= 0),
            CONSTRAINT ck_agent_runs_owner_id
                CHECK (char_length(owner_id) BETWEEN 1 AND {OWNER_ID_MAX}),
            CONSTRAINT ck_agent_runs_last_seq CHECK (last_seq >= 0),
            CONSTRAINT ck_agent_runs_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            CONSTRAINT ck_agent_runs_forked_from
                CHECK (char_length(forked_from) BETWEEN 1 AND {FORKED_FROM_MAX}),
            -- A process holds a lease on exactly the runs it executes.
            CONSTRAINT ck_agent_runs_lease CHECK (
                (status = 'running') = (owner_id IS NOT NULL AND lease_expires_at IS NOT NULL)
            ),
            CONSTRAINT ck_agent_runs_ended
                CHECK ((ended_at IS NOT NULL) = (status IN ({quoted(ENDED_STATUSES)}))),
            CONSTRAINT ck_agent_runs_outcome
                CHECK ((outcome IS NOT NULL) = (status = 'completed')),
            CONSTRAINT ck_agent_runs_error CHECK (status <> 'failed' OR error_code IS NOT NULL),
            -- A replay names both its source and the checkpoint it starts from.
            CONSTRAINT ck_agent_runs_sandbox
                CHECK ((sandbox_of IS NULL) = (forked_from IS NULL))
        )
        """
    )
    # The supervisor claims the oldest queued runs, and recovery finds expired leases.
    op.execute(
        "CREATE INDEX ix_agent_runs_queued_at_id_queued ON ai.agent_runs (queued_at, id) "
        "WHERE status = 'queued'"
    )
    op.execute(
        "CREATE INDEX ix_agent_runs_lease_expires_at_running "
        "ON ai.agent_runs (lease_expires_at) WHERE status = 'running'"
    )
    op.execute(
        "CREATE INDEX ix_agent_runs_thread_id_created_at ON ai.agent_runs (thread_id, created_at)"
    )
    op.execute(
        "CREATE INDEX ix_agent_runs_user_id_created_at ON ai.agent_runs (user_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_agent_runs_sandbox_of ON ai.agent_runs (sandbox_of) "
        "WHERE sandbox_of IS NOT NULL"
    )
    # One open run per conversation: a follow-up waits until the turn before it has ended.
    op.execute(
        "CREATE UNIQUE INDEX uq_agent_runs_thread_open ON ai.agent_runs (thread_id) "
        f"WHERE status IN ({quoted(OPEN_STATUSES)})"
    )


def create_messages_and_events() -> None:
    """Create the messages of each turn and the events of each run."""
    op.execute(
        f"""
        CREATE TABLE ai.agent_messages (
            id uuid NOT NULL DEFAULT uuidv7(),
            created_at timestamptz NOT NULL,
            thread_id uuid NOT NULL,
            run_id uuid NOT NULL,
            user_id uuid NOT NULL,
            role text NOT NULL,
            content text NOT NULL,
            CONSTRAINT pk_agent_messages PRIMARY KEY (id),
            CONSTRAINT fk_agent_messages_thread_id_agent_threads
                FOREIGN KEY (thread_id) REFERENCES ai.agent_threads (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_messages_run_id_agent_runs
                FOREIGN KEY (run_id) REFERENCES ai.agent_runs (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_messages_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT uq_agent_messages_run_id_role UNIQUE (run_id, role),
            CONSTRAINT ck_agent_messages_role CHECK (role IN ({quoted(CHAT_ROLES)})),
            -- The asker's message as sent; the answer as released, which may be empty.
            CONSTRAINT ck_agent_messages_content CHECK (
                (role = 'user' AND char_length(content) BETWEEN 1 AND {MESSAGE_MAX})
                OR (role = 'assistant' AND char_length(content) <= {ANSWER_MAX})
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_agent_messages_thread_id_created_at "
        "ON ai.agent_messages (thread_id, created_at)"
    )
    op.execute(
        f"""
        CREATE TABLE ai.agent_events (
            run_id uuid NOT NULL,
            seq integer NOT NULL,
            type text NOT NULL,
            data jsonb NOT NULL,
            at timestamptz NOT NULL,
            user_id uuid NOT NULL,
            sensitive boolean NOT NULL DEFAULT false,
            CONSTRAINT pk_agent_events PRIMARY KEY (run_id, seq),
            CONSTRAINT fk_agent_events_run_id_agent_runs
                FOREIGN KEY (run_id) REFERENCES ai.agent_runs (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_events_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_agent_events_seq CHECK (seq >= 1),
            CONSTRAINT ck_agent_events_type CHECK (type IN ({quoted(EVENT_TYPES)})),
            CONSTRAINT ck_agent_events_data CHECK (jsonb_typeof(data) = 'object')
        )
        """
    )


def create_feedback() -> None:
    """Create the askers' feedback on their runs."""
    op.execute(
        f"""
        CREATE TABLE ai.agent_feedback (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id uuid NOT NULL,
            user_id uuid NOT NULL,
            rating text NOT NULL,
            tags text[] NOT NULL DEFAULT '{{}}',
            comment text,{ENTITY_COLUMNS},
            CONSTRAINT pk_agent_feedback PRIMARY KEY (id),
            CONSTRAINT fk_agent_feedback_run_id_agent_runs
                FOREIGN KEY (run_id) REFERENCES ai.agent_runs (id) ON DELETE CASCADE,
            CONSTRAINT fk_agent_feedback_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT uq_agent_feedback_run_id_user_id UNIQUE (run_id, user_id),
            CONSTRAINT ck_agent_feedback_rating CHECK (rating IN ({quoted(RATINGS)})),
            CONSTRAINT ck_agent_feedback_tags
                CHECK (tags <@ ARRAY[{quoted(FEEDBACK_TAGS)}]::text[]),
            CONSTRAINT ck_agent_feedback_comment CHECK (char_length(comment) <= {COMMENT_MAX})
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `agent_runs_select`."""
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
