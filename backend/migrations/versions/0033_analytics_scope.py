"""Analytics scope: what the analytics views' owner may read, and which rows each role sees.

The analytics views (revision 0034) belong to `analytics_owner` and read the base tables as that
role, so this revision gives it USAGE on `app` and SELECT on exactly the columns the views read,
on thirteen tables: never `employee_private`, `compensations`, `candidates`, `resumes`, a leave
request's reason or anything in `ai`.

Row-level security, one SELECT policy per table `TO analytics_owner`. Each reads the transaction's
settings inline (`app.role`, `app.employee_id`), never through the app's helper functions, and
ignores break-glass, which is a payroll-support escape and no business of analytics:
- HR and admins see every row, except pay: payroll runs and payslips are HR's alone;
- a manager sees their reporting subtree, themselves included (the closure's depth-0 row), and
  the requisitions they hire for with their applications and moves;
- an employee sees themselves;
- the system role, an empty role and anything else see nothing.
Departments, locations, leave types and holidays are reference data any of the four roles may
read. A
policy looks only at tables earlier in the list (the closure, then employees, then requisitions
and applications), so none recurses. `analytics_owner` owns no base table, so these policies apply
to it with RLS enabled (not forced); `verve_owner`, which owns the tables, is not affected.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0033"
down_revision: str | Sequence[str] | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER = "analytics_owner"

# The columns the views read, per table: nothing else is granted.
COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reporting_closure", ("ancestor_id", "descendant_id", "depth")),
    (
        "employees",
        (
            "id",
            "code",
            "first_name",
            "last_name",
            "preferred_name",
            "title",
            "grade",
            "department_id",
            "location_id",
            "manager_id",
            "employment_type",
            "status",
            "join_date",
            "exit_date",
        ),
    ),
    ("departments", ("id", "name", "code", "parent_id")),
    ("locations", ("id", "name", "city")),
    ("attendance", ("employee_id", "work_date", "status", "mode", "minutes")),
    (
        "leave_requests",
        (
            "employee_id",
            "leave_type_id",
            "start_date",
            "end_date",
            "start_half",
            "end_half",
            "days",
            "status",
        ),
    ),
    ("leave_types", ("id", "code", "name", "paid")),
    ("holidays", ("location_id", "date", "optional")),
    ("payroll_runs", ("id", "period", "status")),
    (
        "payslips",
        (
            "run_id",
            "employee_id",
            "period",
            "department_id",
            "location_id",
            "gross",
            "deductions",
            "net",
            "employer",
            "monthly_ctc",
        ),
    ),
    ("requisitions", ("id", "title", "department_id", "status", "hiring_manager_id", "opened_at")),
    ("applications", ("id", "requisition_id", "stage", "closed_from_stage", "applied_at")),
    ("application_moves", ("application_id", "requisition_id", "to_stage", "moved_at")),
)

# The transaction's settings, read inline: the role and the asker's employee record.
A_ROLE = "current_setting('app.role', true)"
A_ME = "NULLIF(current_setting('app.employee_id', true), '')::uuid"
ALL_ROWS = f"{A_ROLE} IN ('hr', 'admin')"
PAY = f"{A_ROLE} = 'hr'"
ANY_ROLE = f"{A_ROLE} IN ('hr', 'admin', 'manager', 'employee')"


def in_scope(column: str) -> str:
    """Return "the person in `column` is within the asker's scope".

    HR and admins see everyone; a manager their subtree, themselves included; an employee
    themselves.
    """
    return (
        f"{ALL_ROWS} OR ({A_ROLE} = 'manager' AND EXISTS (SELECT 1 FROM app.reporting_closure rc "  # noqa: S608
        f"WHERE rc.ancestor_id = {A_ME} AND rc.descendant_id = {column})) "
        f"OR ({A_ROLE} IN ('manager', 'employee') AND {column} = {A_ME})"
    )


# (table, condition), in an order where a policy reads only tables listed before it.
POLICIES: tuple[tuple[str, str], ...] = (
    ("reporting_closure", f"{ALL_ROWS} OR ancestor_id = {A_ME}"),
    ("employees", in_scope("id")),
    ("departments", ANY_ROLE),
    ("locations", ANY_ROLE),
    ("leave_types", ANY_ROLE),
    ("holidays", ANY_ROLE),
    ("attendance", in_scope("employee_id")),
    ("leave_requests", in_scope("employee_id")),
    ("payroll_runs", PAY),
    ("payslips", PAY),
    ("requisitions", f"{ALL_ROWS} OR ({A_ROLE} = 'manager' AND hiring_manager_id = {A_ME})"),
    (
        "applications",
        f"{ALL_ROWS} OR ({A_ROLE} = 'manager' AND EXISTS (SELECT 1 FROM app.requisitions r "  # noqa: S608
        f"WHERE r.id = requisition_id AND r.hiring_manager_id = {A_ME}))",
    ),
    (
        "application_moves",
        "EXISTS (SELECT 1 FROM app.applications a WHERE a.id = application_id)",
    ),
)


def upgrade() -> None:
    """Grant the views' owner the columns it reads, and scope its rows per role."""
    op.execute(f"GRANT USAGE ON SCHEMA app TO {OWNER}")
    for table, columns in COLUMNS:
        op.execute(f"GRANT SELECT ({', '.join(columns)}) ON app.{table} TO {OWNER}")
    for table, condition in POLICIES:
        op.execute(
            f"CREATE POLICY {table}_analytics_select ON app.{table} "
            f"FOR SELECT TO {OWNER} USING ({condition})"
        )


def downgrade() -> None:
    """Drop the policies and take the grants back."""
    for table, _ in reversed(POLICIES):
        op.execute(f"DROP POLICY {table}_analytics_select ON app.{table}")
    for table, columns in reversed(COLUMNS):
        op.execute(f"REVOKE SELECT ({', '.join(columns)}) ON app.{table} FROM {OWNER}")  # noqa: S608
    op.execute(f"REVOKE USAGE ON SCHEMA app FROM {OWNER}")
