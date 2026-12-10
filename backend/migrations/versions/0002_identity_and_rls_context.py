"""Identity: users, refresh tokens, idempotency keys, and the row-level security helpers.

The helpers read the context each transaction sets with `set_config(..., true)` (see
`verve.core.rls`). They run with the caller's rights (SECURITY INVOKER) and a fixed search path,
and turn a missing or empty setting into NULL, which every policy treats as "deny".

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (name, return type, expression over the setting's value)
HELPERS = (
    ("current_user_id", "uuid", "NULLIF(current_setting('app.user_id', true), '')::uuid"),
    ("current_employee_id", "uuid", "NULLIF(current_setting('app.employee_id', true), '')::uuid"),
    ("current_app_role", "text", "NULLIF(current_setting('app.role', true), '')"),
    (
        "break_glass",
        "boolean",
        "coalesce(NULLIF(current_setting('app.break_glass', true), '') = 'on', false)",
    ),
)


def upgrade() -> None:
    """Create the identity tables and the context helpers."""
    op.execute(
        """
        CREATE TABLE app.users (
            id uuid NOT NULL DEFAULT uuidv7(),
            email citext NOT NULL,
            password_hash text,
            role text NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            employee_id uuid,
            last_login_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL,
            CONSTRAINT pk_users PRIMARY KEY (id),
            CONSTRAINT uq_users_email UNIQUE (email),
            CONSTRAINT uq_users_employee_id UNIQUE (employee_id),
            CONSTRAINT ck_users_role CHECK (role IN ('employee', 'manager', 'hr', 'admin'))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.refresh_tokens (
            id uuid NOT NULL DEFAULT uuidv7(),
            user_id uuid NOT NULL,
            family_id uuid NOT NULL,
            parent_id uuid,
            token_hash bytea NOT NULL,
            issued_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            rotated_at timestamptz,
            revoked_at timestamptz,
            revoked_reason text,
            user_agent text,
            ip inet,
            CONSTRAINT pk_refresh_tokens PRIMARY KEY (id),
            CONSTRAINT uq_refresh_tokens_token_hash UNIQUE (token_hash),
            -- A token rotates at most once: its successor is the only row naming it as parent.
            CONSTRAINT uq_refresh_tokens_parent_id UNIQUE (parent_id),
            CONSTRAINT fk_refresh_tokens_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id) ON DELETE CASCADE,
            CONSTRAINT ck_refresh_tokens_revoked_reason CHECK (
                revoked_reason IN ('logout', 'reuse', 'admin', 'deactivated', 'password_change')
            ),
            CONSTRAINT ck_refresh_tokens_revocation
                CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_refresh_tokens_family_id ON app.refresh_tokens (family_id)")
    op.execute(
        "CREATE INDEX ix_refresh_tokens_user_id_active ON app.refresh_tokens (user_id) "
        "WHERE revoked_at IS NULL"
    )
    op.execute(
        """
        CREATE TABLE app.idempotency_keys (
            user_id uuid NOT NULL,
            key text NOT NULL,
            method text NOT NULL,
            path text NOT NULL,
            request_hash bytea NOT NULL,
            response_status integer,
            response_body jsonb,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_idempotency_keys PRIMARY KEY (user_id, key),
            CONSTRAINT ck_idempotency_keys_key_length CHECK (char_length(key) BETWEEN 1 AND 255)
        )
        """
    )
    for name, returns, expression in HELPERS:
        op.execute(
            f"CREATE FUNCTION app.{name}() RETURNS {returns} "
            "LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, app "
            f"AS $$ SELECT {expression} $$"
        )


def downgrade() -> None:
    """Drop the helpers and the identity tables."""
    for name, _, _ in reversed(HELPERS):
        op.execute(f"DROP FUNCTION app.{name}()")
    op.execute("DROP TABLE app.idempotency_keys")
    op.execute("DROP TABLE app.refresh_tokens")
    op.execute("DROP TABLE app.users")
