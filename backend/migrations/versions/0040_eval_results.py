"""Evaluation results: the loaded reports of the evaluation suites.

This revision adds `ai.eval_runs`, one row per loaded run (its suite, split, mode, times and
counts; its metrics, its metrics by category and its suite's own blocks; the code, dataset,
models, judge and sources it ran with; the digests of its two report files), and
`ai.eval_results`, one row per item and trial of a run (its category, outcome, pass mark, numeric
metrics and a short failure code). Reports are loaded from committed files by the system and
replaced as a whole, never edited: a changed report deletes its run and inserts it again. Ids come
from the application's id factory and times from the report or the Clock, never from `now()`.

Row-level security, one policy per cell as in the earlier revisions: HR, admins and the system
read both tables (no one else reads any); only the system writes and deletes them; nobody changes
a loaded row (UPDATE is revoked).

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0040"
down_revision: str | Sequence[str] | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUITES = ("rag", "agent", "redteam", "text2sql", "screening", "judge")
SPLITS = ("dev", "test")
MODES = ("replay", "fake", "record", "live")
REGISTRY_STATUSES = ("draft", "reviewed", "frozen")
SOURCES = ("live", "fake")
MAX_TRIALS = 5
CATEGORY_MAX = 60
OUTCOME_MAX = 40
FAILURE_MAX = 300
# The report's own patterns (the evaluation reports' schema 1), so a report that validates loads.
RUN_ID = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9]+-(dev|test)-(replay|fake|record|live)-[0-9a-f]{8}$"
METRIC_NAME = r"^[a-z0-9_@.\[\]]+$"
GIT_ID = "^[0-9a-f]{40}$"
SHA256 = "^[0-9a-f]{64}$"
ITEM_ID = "^[a-z0-9-]{3,40}$"
# A grader's reason code, optionally followed by `:` and ids; never a model's text.
FAILURE = "^[a-z_]+(:|$)"

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
# The holders of `ai.quality.read`.
QUALITY = role_in("hr", "admin")
TABLES = ("ai.eval_runs", "ai.eval_results")

# (table, command, condition). There is no UPDATE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = tuple(
    (table, command, condition)
    for table in TABLES
    for command, condition in (
        ("SELECT", f"{QUALITY} OR {SYSTEM}"),
        ("INSERT", SYSTEM),
        ("DELETE", SYSTEM),
    )
)


def upgrade() -> None:
    """Create the runs and their results, their policies and the narrowed privileges."""
    create_eval_runs()
    create_eval_results()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    for table in TABLES:
        op.execute(f"REVOKE UPDATE ON {table} FROM verve_app")


def downgrade() -> None:
    """Drop the results, then the runs; their policies and privileges go with them."""
    op.execute("DROP TABLE ai.eval_results")
    op.execute("DROP TABLE ai.eval_runs")


def create_eval_runs() -> None:
    """Create the runs and the indexes that find a suite's latest and headline runs."""
    op.execute(
        f"""
        CREATE TABLE ai.eval_runs (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id text NOT NULL,
            suite text NOT NULL,
            split text NOT NULL,
            mode text NOT NULL,
            fake_sourced boolean NOT NULL,
            headline boolean NOT NULL DEFAULT false,
            complete boolean NOT NULL,
            started_at timestamptz NOT NULL,
            finished_at timestamptz NOT NULL,
            items integer NOT NULL,
            trials smallint NOT NULL,
            headline_metric text NOT NULL,
            metrics jsonb NOT NULL,
            categories jsonb NOT NULL DEFAULT '[]',
            extra jsonb NOT NULL DEFAULT '{{}}',
            code_tree text NOT NULL,
            code_commit text,
            split_sha256 text NOT NULL,
            registry_status text NOT NULL,
            models jsonb NOT NULL,
            judge jsonb,
            sources text[] NOT NULL,
            anchor_date date NOT NULL,
            report_sha256 text NOT NULL,
            results_sha256 text NOT NULL,
            loaded_at timestamptz NOT NULL,
            CONSTRAINT pk_eval_runs PRIMARY KEY (id),
            CONSTRAINT uq_eval_runs_run_id UNIQUE (run_id),
            CONSTRAINT ck_eval_runs_run_id CHECK (run_id ~ '{RUN_ID}'),
            CONSTRAINT ck_eval_runs_suite CHECK (suite IN ({quoted(SUITES)})),
            CONSTRAINT ck_eval_runs_split CHECK (split IN ({quoted(SPLITS)})),
            CONSTRAINT ck_eval_runs_mode CHECK (mode IN ({quoted(MODES)})),
            -- A headline run is a live run on the test split.
            CONSTRAINT ck_eval_runs_headline
                CHECK (NOT headline OR (split = 'test' AND mode = 'live')),
            CONSTRAINT ck_eval_runs_finished_at CHECK (finished_at >= started_at),
            CONSTRAINT ck_eval_runs_items CHECK (items >= 0),
            CONSTRAINT ck_eval_runs_trials CHECK (trials BETWEEN 1 AND {MAX_TRIALS}),
            CONSTRAINT ck_eval_runs_headline_metric CHECK (headline_metric ~ '{METRIC_NAME}'),
            CONSTRAINT ck_eval_runs_metrics CHECK (jsonb_typeof(metrics) = 'array'),
            CONSTRAINT ck_eval_runs_categories CHECK (jsonb_typeof(categories) = 'array'),
            CONSTRAINT ck_eval_runs_extra CHECK (jsonb_typeof(extra) = 'object'),
            CONSTRAINT ck_eval_runs_code_tree CHECK (code_tree ~ '{GIT_ID}'),
            CONSTRAINT ck_eval_runs_code_commit
                CHECK (code_commit IS NULL OR code_commit ~ '{GIT_ID}'),
            CONSTRAINT ck_eval_runs_split_sha256 CHECK (split_sha256 ~ '{SHA256}'),
            CONSTRAINT ck_eval_runs_registry_status
                CHECK (registry_status IN ({quoted(REGISTRY_STATUSES)})),
            CONSTRAINT ck_eval_runs_models CHECK (jsonb_typeof(models) = 'array'),
            CONSTRAINT ck_eval_runs_judge CHECK (judge IS NULL OR jsonb_typeof(judge) = 'object'),
            CONSTRAINT ck_eval_runs_sources CHECK (sources <@ ARRAY[{quoted(SOURCES)}]::text[]),
            CONSTRAINT ck_eval_runs_report_sha256 CHECK (report_sha256 ~ '{SHA256}'),
            CONSTRAINT ck_eval_runs_results_sha256 CHECK (results_sha256 ~ '{SHA256}')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_eval_runs_suite_split_finished_at "
        "ON ai.eval_runs (suite, split, finished_at DESC)"
    )
    op.execute("CREATE INDEX ix_eval_runs_suite_headline ON ai.eval_runs (suite) WHERE headline")


def create_eval_results() -> None:
    """Create the results, deleted with their run, and the index a run's categories read."""
    op.execute(
        f"""
        CREATE TABLE ai.eval_results (
            run_id uuid NOT NULL,
            item_id text NOT NULL,
            trial smallint NOT NULL,
            category text NOT NULL,
            outcome text NOT NULL,
            passed boolean,
            metrics jsonb NOT NULL DEFAULT '{{}}',
            failure text,
            CONSTRAINT pk_eval_results PRIMARY KEY (run_id, item_id, trial),
            CONSTRAINT fk_eval_results_run_id_eval_runs
                FOREIGN KEY (run_id) REFERENCES ai.eval_runs (id) ON DELETE CASCADE,
            CONSTRAINT ck_eval_results_item_id CHECK (item_id ~ '{ITEM_ID}'),
            CONSTRAINT ck_eval_results_trial CHECK (trial BETWEEN 0 AND {MAX_TRIALS - 1}),
            CONSTRAINT ck_eval_results_category
                CHECK (char_length(category) BETWEEN 1 AND {CATEGORY_MAX}),
            CONSTRAINT ck_eval_results_outcome
                CHECK (char_length(outcome) BETWEEN 1 AND {OUTCOME_MAX}),
            CONSTRAINT ck_eval_results_metrics CHECK (jsonb_typeof(metrics) = 'object'),
            -- A grader's reason code and ids, never a model's text.
            CONSTRAINT ck_eval_results_failure CHECK (
                failure IS NULL
                OR (char_length(failure) <= {FAILURE_MAX} AND failure ~ '{FAILURE}')
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_eval_results_run_id_category ON ai.eval_results (run_id, category)")


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `eval_runs_select`."""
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
