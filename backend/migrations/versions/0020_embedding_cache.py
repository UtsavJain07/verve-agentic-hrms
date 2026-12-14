"""The embedding cache: vectors of texts embedded before, so a text is sent once per model.

One row holds the vector of one text for one embedding model, keyed by the model's id (its pooling
included, such as `@cf/baai/bge-small-en-v1.5:cls`, since vectors of another pooling cannot be
compared) and the SHA-256 of the exact text sent, a question's instruction prefix included. A
cached vector never changes, so the table has no version and the app role may not update it.

Row-level security: only the system reads, adds and deletes rows. The cache holds vectors of
passages that not everyone may read, so the gateway reads and writes it in a `system` transaction
of its own and no person's role ever sees it. Without a context nothing is visible.

No shared list learns a value from this revision.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHA256_BYTES = 32
# The length of bge-small's vectors, and of the fake embedder's.
DIMENSIONS = 384
MODEL_MAX = 100

# The context helper, as in the earlier revisions: a revision is a frozen copy, so it is
# repeated here rather than imported.
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")

# (table, command, condition). There is no UPDATE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.embedding_cache", "SELECT", SYSTEM),
    ("ai.embedding_cache", "INSERT", SYSTEM),
    ("ai.embedding_cache", "DELETE", SYSTEM),
)


def upgrade() -> None:
    """Create the cache's table and its policies."""
    create_cache()
    op.execute("ALTER TABLE ai.embedding_cache ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # Another vector for the same text is another model's: a cached one is never changed.
    op.execute("REVOKE UPDATE ON ai.embedding_cache FROM verve_app")


def downgrade() -> None:
    """Drop the cache's table; its policies go with it."""
    op.execute("DROP TABLE ai.embedding_cache")


def create_cache() -> None:
    """Create the table of cached vectors."""
    op.execute(
        f"""
        CREATE TABLE ai.embedding_cache (
            model text NOT NULL,
            text_sha256 bytea NOT NULL,
            embedding vector({DIMENSIONS}) NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_embedding_cache PRIMARY KEY (model, text_sha256),
            CONSTRAINT ck_embedding_cache_model
                CHECK (char_length(model) BETWEEN 1 AND {MODEL_MAX}),
            CONSTRAINT ck_embedding_cache_text_sha256
                CHECK (octet_length(text_sha256) = {SHA256_BYTES})
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `embedding_cache_select`."""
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
