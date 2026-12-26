"""Analytics questions and pins: the log of questions asked and the answers people pinned.

`ai.analytics_queries` keeps one row per question asked of the analytics views, from the page,
from Vera or from an evaluation: the question, how it ended, how many statements were drafted, the
statement that ran (and the first one, when it was corrected), the validator's rejections, the
chart, the row count, the time taken, flags, and the model and prompt that drafted it. It is the
security trail of rejected statements, kept for 90 days.

`app.analytics_pins` keeps the answers a person pinned to the Command Center: the question, its
statement (once per person and statement) and its chart, with a title. A pin is validated and run
again for its viewer every time it is shown.

Row-level security, one policy per cell as in the earlier revisions:
- questions: the asker and the system read and write theirs; HR and admins read every question
  (the log is how they review what was refused); only the system deletes (retention); nobody
  changes a question once logged (UPDATE is revoked);
- pins: their owner and the system read, add, change and remove them.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0035"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANNELS = ("ui", "agent", "eval")
STATUSES = ("answered", "rejected", "failed", "timed_out", "degraded", "refused")
FLAGS = ("question_flagged", "limit_clamped", "chart_fallback", "sensitive")
SOURCES = ("live", "fake")
QUESTION_MAX = 500
SQL_MAX = 4000
TITLE_MAX = 80
MODEL_ID_MAX = 100
# A refused question drafts no statement; any other drafts one, and a correction a second.
MAX_ATTEMPTS = 2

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
QUALITY = role_in("hr", "admin")

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.analytics_queries", "SELECT", f"{OWN} OR {QUALITY} OR {SYSTEM}"),
    ("ai.analytics_queries", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("ai.analytics_queries", "DELETE", SYSTEM),
    ("app.analytics_pins", "SELECT", f"{OWN} OR {SYSTEM}"),
    ("app.analytics_pins", "INSERT", f"{OWN} OR {SYSTEM}"),
    ("app.analytics_pins", "UPDATE", f"{OWN} OR {SYSTEM}"),
    ("app.analytics_pins", "DELETE", f"{OWN} OR {SYSTEM}"),
)


def upgrade() -> None:
    """Create the questions log and the pins, their policies and the narrowed privileges."""
    create_analytics_queries()
    create_analytics_pins()
    for table in ("ai.analytics_queries", "app.analytics_pins"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON ai.analytics_queries FROM verve_app")


def downgrade() -> None:
    """Drop both tables; their policies and privileges go with them."""
    op.execute("DROP TABLE app.analytics_pins")
    op.execute("DROP TABLE ai.analytics_queries")


def create_analytics_queries() -> None:
    """Create the questions log and the index that lists a person's questions, newest first."""
    op.execute(
        f"""
        CREATE TABLE ai.analytics_queries (
            id uuid NOT NULL DEFAULT uuidv7(),
            created_at timestamptz NOT NULL,
            user_id uuid NOT NULL,
            channel text NOT NULL,
            run_id uuid,
            question text NOT NULL,
            status text NOT NULL,
            attempts smallint NOT NULL,
            sql text,
            first_sql text,
            rejections jsonb NOT NULL DEFAULT '[]',
            chart jsonb,
            row_count integer,
            elapsed_ms integer,
            flags text[] NOT NULL DEFAULT '{{}}',
            model text,
            prompt_id text,
            prompt_version smallint,
            request_sha256 char(64),
            source text,
            CONSTRAINT pk_analytics_queries PRIMARY KEY (id),
            CONSTRAINT fk_analytics_queries_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_analytics_queries_channel CHECK (channel IN ({quoted(CHANNELS)})),
            CONSTRAINT ck_analytics_queries_question
                CHECK (char_length(question) BETWEEN 1 AND {QUESTION_MAX}),
            CONSTRAINT ck_analytics_queries_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_analytics_queries_attempts CHECK (attempts BETWEEN 0 AND {MAX_ATTEMPTS}),
            -- Only a refused question is never drafted; a call the model was paused for counts.
            CONSTRAINT ck_analytics_queries_refused CHECK ((status = 'refused') = (attempts = 0)),
            CONSTRAINT ck_analytics_queries_sql CHECK (char_length(sql) <= {SQL_MAX}),
            CONSTRAINT ck_analytics_queries_first_sql CHECK (char_length(first_sql) <= {SQL_MAX}),
            -- A first statement is kept only when a second one replaced it.
            CONSTRAINT ck_analytics_queries_corrected
                CHECK (first_sql IS NULL OR attempts = {MAX_ATTEMPTS}),
            CONSTRAINT ck_analytics_queries_rejections CHECK (jsonb_typeof(rejections) = 'array'),
            CONSTRAINT ck_analytics_queries_chart CHECK (jsonb_typeof(chart) = 'object'),
            CONSTRAINT ck_analytics_queries_row_count CHECK (row_count >= 0),
            CONSTRAINT ck_analytics_queries_elapsed_ms CHECK (elapsed_ms >= 0),
            -- An answered question has its statement and its rows.
            CONSTRAINT ck_analytics_queries_answered CHECK (
                status <> 'answered' OR (sql IS NOT NULL AND row_count IS NOT NULL)
            ),
            CONSTRAINT ck_analytics_queries_flags CHECK (flags <@ ARRAY[{quoted(FLAGS)}]::text[]),
            CONSTRAINT ck_analytics_queries_model
                CHECK (char_length(model) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_analytics_queries_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_analytics_queries_prompt_version CHECK (prompt_version >= 1),
            -- The prompt is recorded whole or not at all.
            CONSTRAINT ck_analytics_queries_prompt
                CHECK ((prompt_id IS NULL) = (prompt_version IS NULL)),
            CONSTRAINT ck_analytics_queries_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_analytics_queries_source CHECK (source IN ({quoted(SOURCES)}))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_analytics_queries_user_id_created_at "
        "ON ai.analytics_queries (user_id, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_analytics_queries_created_at ON ai.analytics_queries (created_at)")


def create_analytics_pins() -> None:
    """Create the pins: one per person and statement."""
    op.execute(
        f"""
        CREATE TABLE app.analytics_pins (
            id uuid NOT NULL DEFAULT uuidv7(),
            user_id uuid NOT NULL,
            question text NOT NULL,
            sql text NOT NULL,
            sql_sha256 char(64) NOT NULL,
            chart jsonb NOT NULL,
            title text NOT NULL,
            query_id uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_analytics_pins PRIMARY KEY (id),
            CONSTRAINT uq_analytics_pins_user_id_sql_sha256 UNIQUE (user_id, sql_sha256),
            CONSTRAINT fk_analytics_pins_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_analytics_pins_question
                CHECK (char_length(question) BETWEEN 1 AND {QUESTION_MAX}),
            CONSTRAINT ck_analytics_pins_sql CHECK (char_length(sql) BETWEEN 1 AND {SQL_MAX}),
            CONSTRAINT ck_analytics_pins_sql_sha256 CHECK (sql_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_analytics_pins_chart CHECK (jsonb_typeof(chart) = 'object'),
            CONSTRAINT ck_analytics_pins_title CHECK (char_length(title) BETWEEN 1 AND {TITLE_MAX})
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `analytics_pins_select`."""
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
