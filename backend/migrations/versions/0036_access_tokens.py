"""Personal access tokens: the tokens people create for their MCP clients, such as an editor.

`app.personal_access_tokens` holds each token's name, display prefix (`vrv_pat_` and 8 more
characters), SHA-256 hash (never the token), scopes, expiry (at most 90 days after creation),
last use and revocation. A person's tokens that are not revoked have distinct names (compared
without case); the daily job finds the tokens past their expiry through a partial index.

Row-level security, one policy per cell as in the earlier revisions: a person reads, creates and
revokes their own tokens; the system reads and updates every token (verifying a token by its hash,
revoking a deactivated person's tokens, marking expired ones) and is the only one that deletes.
The app role may update only the columns a use, a revocation and the bookkeeping move.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0036"
down_revision: str | Sequence[str] | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCOPES = (
    "hr.read",
    "hr.write",
    "pay.read.self",
    "knowledge.read",
    "recruiting.read",
    "analytics.read",
)
REASONS = ("user", "admin", "deactivated", "password_change", "expired")
NAME_MAX = 60
MAX_SCOPES = len(SCOPES)
LONGEST_EXPIRY = "90 days"
# Updatable by the app role: a use, a revocation, and the bookkeeping columns.
UPDATABLE = ("last_used_at", "revoked_at", "revoked_reason", "updated_at", "version")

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
    ("app.personal_access_tokens", "SELECT", f"{OWN} OR {SYSTEM}"),
    ("app.personal_access_tokens", "INSERT", OWN),
    ("app.personal_access_tokens", "UPDATE", f"{OWN} OR {SYSTEM}"),
    ("app.personal_access_tokens", "DELETE", SYSTEM),
)


def upgrade() -> None:
    """Create the tokens, their policies and the narrowed privileges."""
    create_personal_access_tokens()
    op.execute("ALTER TABLE app.personal_access_tokens ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON app.personal_access_tokens FROM verve_app")
    op.execute(f"GRANT UPDATE ({', '.join(UPDATABLE)}) ON app.personal_access_tokens TO verve_app")


def downgrade() -> None:
    """Drop the tokens; their policies and privileges go with them."""
    op.execute("DROP TABLE app.personal_access_tokens")


def create_personal_access_tokens() -> None:
    """Create the tokens and the indexes that read them by owner, by name and for expiry."""
    op.execute(
        f"""
        CREATE TABLE app.personal_access_tokens (
            id uuid NOT NULL DEFAULT uuidv7(),
            user_id uuid NOT NULL,
            name text NOT NULL,
            prefix text NOT NULL,
            token_hash bytea NOT NULL,
            scopes text[] NOT NULL,
            expires_at timestamptz NOT NULL,
            last_used_at timestamptz,
            revoked_at timestamptz,
            revoked_reason text,{ENTITY_COLUMNS},
            CONSTRAINT pk_personal_access_tokens PRIMARY KEY (id),
            CONSTRAINT fk_personal_access_tokens_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT uq_personal_access_tokens_token_hash UNIQUE (token_hash),
            CONSTRAINT ck_personal_access_tokens_name
                CHECK (name = btrim(name) AND char_length(name) BETWEEN 1 AND {NAME_MAX}),
            CONSTRAINT ck_personal_access_tokens_prefix
                CHECK (prefix ~ '^vrv_pat_[A-Za-z0-9_-]{{8}}$'),
            CONSTRAINT ck_personal_access_tokens_token_hash CHECK (octet_length(token_hash) = 32),
            CONSTRAINT ck_personal_access_tokens_scopes CHECK (
                cardinality(scopes) BETWEEN 1 AND {MAX_SCOPES}
                AND scopes <@ ARRAY[{quoted(SCOPES)}]::text[]
            ),
            -- A token that makes changes also reads: a change's preview reads first.
            CONSTRAINT ck_personal_access_tokens_write_reads
                CHECK (NOT ('hr.write' = ANY (scopes)) OR 'hr.read' = ANY (scopes)),
            CONSTRAINT ck_personal_access_tokens_expires_at CHECK (
                expires_at > created_at AND expires_at <= created_at + interval '{LONGEST_EXPIRY}'
            ),
            CONSTRAINT ck_personal_access_tokens_revoked_reason
                CHECK (revoked_reason IN ({quoted(REASONS)})),
            -- Revoked at a time, and for a reason, or neither.
            CONSTRAINT ck_personal_access_tokens_revoked
                CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_personal_access_tokens_user_id_created_at "
        "ON app.personal_access_tokens (user_id, created_at DESC)"
    )
    # A person's live tokens have distinct names; a revoked token frees its name.
    op.execute(
        "CREATE UNIQUE INDEX uq_personal_access_tokens_user_id_name_live "
        "ON app.personal_access_tokens (user_id, lower(name)) WHERE revoked_at IS NULL"
    )
    # The daily job reads the live tokens past their expiry.
    op.execute(
        "CREATE INDEX ix_personal_access_tokens_expires_at_live "
        "ON app.personal_access_tokens (expires_at) WHERE revoked_at IS NULL"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `personal_access_tokens_select`."""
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
