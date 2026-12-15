"""Checkpoints of the assistant's graph: the LangGraph saver's tables, in schema `langgraph`.

The saver (`langgraph-checkpoint-postgres` 3.3.0) creates its tables itself when `setup()` runs,
from a list of ten statements whose position is the version it records in
`checkpoint_migrations`. Here the same ten statements run once, as the schema's owner, in schema
`langgraph` (made by the first revision, with the app role's usage and default privileges), and
the ledger is filled with versions 0 to 9, so the saver finds itself set up and never changes the
schema at runtime. The statements are a frozen copy of the pinned list (a test compares them),
with two differences: each table is named with its schema, and the three indexes are built
without `CONCURRENTLY`, which cannot run inside a migration's transaction (the tables are empty).

The tables have no row-level security: the saver's connections carry no request context. Only the
checkpoint store opens them, and the API reads a run's checkpoints only after checking that the
caller may read the run. A checkpoint's `thread_id` is its run's id.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "langgraph"
# The saver's migrations, in its order; the position of each is the version it records.
SAVER_MIGRATIONS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS langgraph.checkpoint_migrations (
    v INTEGER PRIMARY KEY
);""",
    """CREATE TABLE IF NOT EXISTS langgraph.checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    type TEXT,
    checkpoint JSONB NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);""",
    """CREATE TABLE IF NOT EXISTS langgraph.checkpoint_blobs (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    version TEXT NOT NULL,
    type TEXT NOT NULL,
    blob BYTEA,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);""",
    """CREATE TABLE IF NOT EXISTS langgraph.checkpoint_writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    type TEXT,
    blob BYTEA NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);""",
    "ALTER TABLE langgraph.checkpoint_blobs ALTER COLUMN blob DROP not null;",
    "SELECT 1;",
    """
    CREATE INDEX IF NOT EXISTS checkpoints_thread_id_idx ON langgraph.checkpoints(thread_id);
    """,
    """
    CREATE INDEX IF NOT EXISTS checkpoint_blobs_thread_id_idx ON langgraph.checkpoint_blobs(thread_id);
    """,  # noqa: E501 - the saver's statement, as it is written
    """
    CREATE INDEX IF NOT EXISTS checkpoint_writes_thread_id_idx ON langgraph.checkpoint_writes(thread_id);
    """,  # noqa: E501 - the saver's statement, as it is written
    """ALTER TABLE langgraph.checkpoint_writes ADD COLUMN IF NOT EXISTS task_path TEXT NOT NULL DEFAULT '';""",  # noqa: E501
)
# The saver's tables, the ledger last: it is the one a downgrade must not leave behind alone.
TABLES = (
    "langgraph.checkpoint_writes",
    "langgraph.checkpoint_blobs",
    "langgraph.checkpoints",
    "langgraph.checkpoint_migrations",
)


def upgrade() -> None:
    """Create the saver's tables and record every one of its migrations as done."""
    for statement in SAVER_MIGRATIONS:
        op.execute(statement)
    versions = ", ".join(f"({version})" for version in range(len(SAVER_MIGRATIONS)))
    op.execute(f"INSERT INTO langgraph.checkpoint_migrations (v) VALUES {versions}")  # noqa: S608


def downgrade() -> None:
    """Drop the saver's tables; the checkpoints go with them."""
    op.execute(f"DROP TABLE {', '.join(TABLES)}")
