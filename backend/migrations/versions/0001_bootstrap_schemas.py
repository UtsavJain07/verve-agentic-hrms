"""Bootstrap schemas: the six schemas, their owners and the app role's default privileges.

There are no domain tables yet. This runs as `verve_owner`, after `verve db bootstrap` created
the roles and the extensions with an admin connection.

Revision ID: 0001
Revises:
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the schemas and grant the app role what it may do in each."""
    # The bootstrap already created these; listing them here documents the dependency.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    op.execute("CREATE SCHEMA app AUTHORIZATION verve_owner")
    op.execute("CREATE SCHEMA audit AUTHORIZATION verve_owner")
    op.execute("CREATE SCHEMA ai AUTHORIZATION verve_owner")
    op.execute("CREATE SCHEMA procrastinate AUTHORIZATION verve_owner")
    op.execute("CREATE SCHEMA langgraph AUTHORIZATION verve_owner")
    # Text-to-SQL views belong to analytics_owner, a role that owns no base tables.
    op.execute("CREATE SCHEMA analytics AUTHORIZATION analytics_owner")

    op.execute("GRANT USAGE ON SCHEMA app, ai, audit, procrastinate, langgraph TO verve_app")
    op.execute("GRANT USAGE ON SCHEMA analytics TO verve_analytics")

    # Tables and sequences the owner creates from now on get these grants automatically.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE verve_owner IN SCHEMA app, ai, procrastinate, langgraph "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO verve_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE verve_owner IN SCHEMA app, ai, procrastinate, langgraph "
        "GRANT USAGE, SELECT ON SEQUENCES TO verve_app"
    )
    # The audit log is append-only for the app: it may read and insert, never update or delete.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE verve_owner IN SCHEMA audit "
        "GRANT SELECT, INSERT ON TABLES TO verve_app"
    )
    # Readiness compares the database's revision with the one the code expects.
    op.execute("GRANT SELECT ON public.alembic_version TO verve_app")


def downgrade() -> None:
    """Drop the schemas; RESTRICT refuses while anything still lives inside them.

    Default privileges and grants go with their schemas. The extensions stay: the bootstrap
    owns them.
    """
    op.execute("REVOKE SELECT ON public.alembic_version FROM verve_app")
    op.execute("DROP SCHEMA analytics RESTRICT")
    op.execute("DROP SCHEMA langgraph RESTRICT")
    op.execute("DROP SCHEMA procrastinate RESTRICT")
    op.execute("DROP SCHEMA ai RESTRICT")
    op.execute("DROP SCHEMA audit RESTRICT")
    op.execute("DROP SCHEMA app RESTRICT")
