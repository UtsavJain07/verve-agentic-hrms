"""Row-level security on every protected table.

Each policy below is one cell of the access table: which rows the app role may see or change,
given the context the transaction set. A command with no policy on a table is denied. Policies
apply to `verve_app` only. RLS is enabled but not forced: the owner role runs only migrations,
the seed and restores (a forced policy would refuse the owner's `COPY` during a restore), and the
API refuses to start as the owner.

Helper calls are wrapped as `(SELECT ...)`, so Postgres evaluates them once per query rather than
once per row, and "in my reporting subtree" is one indexed lookup in `app.reporting_closure`.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


def in_my_subtree(column: str) -> str:
    """Return the condition "`column` is someone below me in the reporting hierarchy"."""
    below_me = f"rc.ancestor_id = {ME} AND rc.descendant_id = {column} AND rc.depth > 0"
    # Built only from this module's constants; nothing here comes from input.
    return f"EXISTS (SELECT 1 FROM app.reporting_closure rc WHERE {below_me})"  # noqa: S608


SYSTEM = role_in("system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
SELF_SUBTREE_OR_PEOPLE_ADMINS = (
    f"employee_id = {ME} OR {in_my_subtree('employee_id')} OR {PEOPLE_ADMINS}"
)

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.users", "SELECT", f"id = {UID} OR {PEOPLE_ADMINS}"),
    ("app.users", "INSERT", PEOPLE_ADMINS),
    # Not even one's own row: a direct update could change one's own role. A password change
    # updates the row as the system, after the API has checked the current password.
    ("app.users", "UPDATE", role_in("admin", "system")),
    ("app.refresh_tokens", "SELECT", f"{SYSTEM} OR user_id = {UID}"),
    ("app.refresh_tokens", "INSERT", SYSTEM),
    ("app.refresh_tokens", "UPDATE", SYSTEM),
    ("app.refresh_tokens", "DELETE", SYSTEM),
    ("app.idempotency_keys", "SELECT", f"user_id = {UID}"),
    ("app.idempotency_keys", "INSERT", f"user_id = {UID}"),
    ("app.idempotency_keys", "UPDATE", f"user_id = {UID}"),
    ("app.idempotency_keys", "DELETE", f"user_id = {UID}"),
    ("app.departments", "SELECT", SIGNED_IN),
    ("app.departments", "INSERT", PEOPLE_ADMINS),
    ("app.departments", "UPDATE", PEOPLE_ADMINS),
    ("app.locations", "SELECT", SIGNED_IN),
    ("app.locations", "INSERT", PEOPLE_ADMINS),
    ("app.locations", "UPDATE", PEOPLE_ADMINS),
    # The public directory: every signed-in user sees everyone's public record.
    ("app.employees", "SELECT", SIGNED_IN),
    ("app.employees", "INSERT", PEOPLE_ADMINS),
    ("app.employees", "UPDATE", PEOPLE_ADMINS),
    ("app.employee_private", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.employee_private", "INSERT", PEOPLE_ADMINS),
    ("app.employee_private", "UPDATE", f"employee_id = {ME} OR {PEOPLE_ADMINS}"),
    # Pay: yourself or HR. Managers never; admins only during an audited break-glass read.
    (
        "app.compensations",
        "SELECT",
        f"employee_id = {ME} OR {role_in('hr', 'system')} "
        f"OR ({ROLE} = 'admin' AND (SELECT app.break_glass()))",
    ),
    ("app.compensations", "INSERT", role_in("hr", "system")),
    ("app.job_history", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.job_history", "INSERT", PEOPLE_ADMINS),
    ("app.reporting_closure", "SELECT", SIGNED_IN),
    ("app.reporting_closure", "INSERT", PEOPLE_ADMINS),
    ("app.reporting_closure", "DELETE", PEOPLE_ADMINS),
    ("audit.audit_log", "SELECT", PEOPLE_ADMINS),
    # Users write audit rows in their own name; only the system may name another actor or none.
    ("audit.audit_log", "INSERT", f"actor_user_id = {UID} OR {SYSTEM}"),
)

TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `users_select`."""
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


def upgrade() -> None:
    """Enable row-level security and create every policy."""
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))


def downgrade() -> None:
    """Drop every policy and disable row-level security."""
    for table, command, _ in reversed(POLICIES):
        op.execute(f"DROP POLICY {policy_name(table, command)} ON {table}")
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
