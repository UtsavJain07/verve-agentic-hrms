"""Row-level security on the tables of jobs, notifications, time, leave and approvals.

The same rules as the earlier policies: each policy is one cell of the access table, a command
without a policy is denied, and policies apply to `verve_app` only. Most state changes of leave,
approvals and the public availability are made by the services in a `system` block after they
have checked who may make them, so the database refuses the same change made any other way.

Grants narrow what policies cannot: the leave ledger and the email outbox are insert-only, and a
user may change only the `read_at` of their notifications. The system may now also see and
remove idempotency keys, which the nightly pruning does once they are a day old (a delete only
reaches the rows its role can see).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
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
HR = role_in("hr", "system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
OWN_USER_ROWS = f"user_id = {UID} OR {SYSTEM}"
SELF_OR_SYSTEM = f"employee_id = {ME} OR {SYSTEM}"
SELF_SUBTREE_OR_PEOPLE_ADMINS = (
    f"employee_id = {ME} OR {in_my_subtree('employee_id')} OR {PEOPLE_ADMINS}"
)

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    # The outbox is the system's: services write events inside a system block.
    ("app.domain_events", "SELECT", SYSTEM),
    ("app.domain_events", "INSERT", SYSTEM),
    ("app.domain_events", "UPDATE", SYSTEM),
    ("app.domain_events", "DELETE", SYSTEM),
    ("app.notifications", "SELECT", OWN_USER_ROWS),
    ("app.notifications", "INSERT", SYSTEM),
    ("app.notifications", "UPDATE", OWN_USER_ROWS),
    ("app.notification_preferences", "SELECT", OWN_USER_ROWS),
    ("app.notification_preferences", "INSERT", OWN_USER_ROWS),
    ("app.notification_preferences", "UPDATE", OWN_USER_ROWS),
    # Every "sent" email stays here for admins to read; nothing leaves the system.
    ("app.email_outbox", "SELECT", role_in("admin", "system")),
    ("app.email_outbox", "INSERT", SYSTEM),
    ("app.holidays", "SELECT", SIGNED_IN),
    ("app.holidays", "INSERT", HR),
    ("app.holidays", "UPDATE", HR),
    ("app.holidays", "DELETE", HR),
    # People clock in and out themselves; corrections, leave and the nightly close are the
    # system's.
    ("app.attendance", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.attendance", "INSERT", SELF_OR_SYSTEM),
    ("app.attendance", "UPDATE", SELF_OR_SYSTEM),
    ("app.attendance", "DELETE", SYSTEM),
    ("app.regularisations", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.regularisations", "INSERT", SELF_OR_SYSTEM),
    ("app.regularisations", "UPDATE", SELF_OR_SYSTEM),
    ("app.leave_types", "SELECT", SIGNED_IN),
    ("app.leave_types", "INSERT", HR),
    ("app.leave_types", "UPDATE", HR),
    # HR writes adjustments in its own name; every other entry is the system's.
    ("app.leave_ledger", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.leave_ledger", "INSERT", HR),
    ("app.leave_locks", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.leave_locks", "INSERT", PEOPLE_ADMINS),
    # Taking the lock (`SELECT ... FOR UPDATE`) needs an update policy; only the system has one.
    ("app.leave_locks", "UPDATE", SYSTEM),
    # People apply for themselves, managers for their subtree, HR and admins for anyone; every
    # later change of state goes through the services.
    ("app.leave_requests", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.leave_requests", "INSERT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.leave_requests", "UPDATE", SYSTEM),
    # The public projection: everyone sees who is out, nobody sees why.
    ("app.availability", "SELECT", SIGNED_IN),
    ("app.availability", "INSERT", SYSTEM),
    ("app.availability", "UPDATE", SYSTEM),
    ("app.availability", "DELETE", SYSTEM),
    (
        "app.approvals",
        "SELECT",
        f"requested_by = {ME} OR approver_id = {ME} OR {PEOPLE_ADMINS}",
    ),
    ("app.approvals", "INSERT", SYSTEM),
    ("app.approvals", "UPDATE", SYSTEM),
)

TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))
# The idempotency keys' policies before and after: their owner, and now the pruning job too.
IDEMPOTENCY_PRUNED = ("SELECT", "DELETE")
IDEMPOTENCY_BEFORE = f"user_id = {UID}"
IDEMPOTENCY_AFTER = f"user_id = {UID} OR {SYSTEM}"


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `notifications_select`."""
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


def replace_policy(table: str, command: str, condition: str) -> None:
    """Drop one cell's policy and create it again with a new condition."""
    op.execute(f"DROP POLICY {policy_name(table, command)} ON {table}")
    op.execute(create_policy(table, command, condition))


def upgrade() -> None:
    """Enable row-level security, create the policies and narrow the grants."""
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    for command in IDEMPOTENCY_PRUNED:
        replace_policy("app.idempotency_keys", command, IDEMPOTENCY_AFTER)
    op.execute("REVOKE UPDATE, DELETE ON app.leave_ledger FROM verve_app")
    op.execute("REVOKE UPDATE, DELETE ON app.email_outbox FROM verve_app")
    op.execute("REVOKE UPDATE ON app.notifications FROM verve_app")
    op.execute("GRANT UPDATE (read_at) ON app.notifications TO verve_app")


def downgrade() -> None:
    """Restore the grants, drop the policies and disable row-level security."""
    op.execute("REVOKE UPDATE (read_at) ON app.notifications FROM verve_app")
    op.execute("GRANT UPDATE ON app.notifications TO verve_app")
    op.execute("GRANT UPDATE, DELETE ON app.email_outbox TO verve_app")
    op.execute("GRANT UPDATE, DELETE ON app.leave_ledger TO verve_app")
    for command in IDEMPOTENCY_PRUNED:
        replace_policy("app.idempotency_keys", command, IDEMPOTENCY_BEFORE)
    for table, command, _ in reversed(POLICIES):
        op.execute(f"DROP POLICY {policy_name(table, command)} ON {table}")
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
