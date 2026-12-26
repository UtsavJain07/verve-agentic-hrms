"""Analytics views: the read-only views questions about the company's people data run on.

Seven views in schema `analytics`, each `WITH (security_barrier)` and owned by `analytics_owner`,
so they read the base tables as that role, under the policies of revision 0033: every person sees
only the rows of their scope, and the barrier keeps a question's own conditions from running
before the policies' do. The views are not `security_invoker`. Nobody but `verve_analytics` may
read them (`REVOKE ALL ... FROM PUBLIC`), and that role may read nothing else.

Business time is `app.today`, which the executor sets from the app's clock; without it the month
series are empty. The views:
- `employees_dim`: one row per person, with their department, office and manager's code; no pay
  and nothing private;
- `headcount_monthly`: per month (from the earliest join to today's month), department and
  office, the people employed at the month's end (today, for this month), and who joined and left
  in it; each person counts in their current department and office;
- `attrition_monthly`: per month and department, the people employed on its first day, those who
  left in it, and the rate (leavers over that headcount, NULL when it is zero);
- `attendance_daily`: one row per person and day of attendance;
- `leave_daily`: approved leave, one row per person and working day, with 1.0 for a whole day
  and 0.5 for a half; weekends and the office's holidays are left out, and optional holidays
  count as working days, as a request's days are counted;
- `payroll_monthly`: per month, department and office, the payslips of finalized and paid runs
  (HR only, by the payslips' policy), with cost as gross plus the employer's contributions;
- `hiring_funnel`: per requisition and stage (applied to hired), the applications that reached
  the stage (it is or was their stage, or they were closed at or beyond it) and those in it now.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0034"
down_revision: str | Sequence[str] | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER = "analytics_owner"
READER = "verve_analytics"
# Business today, from the executor; NULL when unset.
TODAY = "NULLIF(current_setting('app.today', true), '')::date"
# The pipeline's stages in order; a closed application (rejected, withdrawn) has none.
STAGES = ("applied", "screening", "interview", "offer", "hired")

EMPLOYEES_DIM = """
SELECT
    e.id AS employee_id,
    e.code,
    coalesce(e.preferred_name, e.first_name) || ' ' || e.last_name AS name,
    d.name AS department,
    d.code AS department_code,
    l.name AS location,
    e.title,
    e.grade,
    e.employment_type,
    e.status,
    e.join_date,
    e.exit_date,
    m.code AS manager_code
FROM app.employees e
JOIN app.departments d ON d.id = e.department_id
JOIN app.locations l ON l.id = e.location_id
LEFT JOIN app.employees m ON m.id = e.manager_id
"""

# The months from the earliest join to today's, each with the day its numbers are read on: its
# last day, or today for this month.
MONTHS = f"""
months AS (
    SELECT series::date AS month,
           least((series + interval '1 month' - interval '1 day')::date, bounds.today) AS as_of
    FROM (SELECT {TODAY} AS today) AS bounds,
         generate_series(
             (SELECT date_trunc('month', min(join_date))::timestamp FROM app.employees),
             date_trunc('month', bounds.today)::timestamp,
             interval '1 month'
         ) AS series
    WHERE bounds.today IS NOT NULL
),
people AS (
    SELECT e.join_date, e.exit_date, d.name AS department, l.name AS location
    FROM app.employees e
    JOIN app.departments d ON d.id = e.department_id
    JOIN app.locations l ON l.id = e.location_id
)"""  # noqa: S608

HEADCOUNT_MONTHLY = f"""
WITH {MONTHS}
SELECT
    m.month,
    p.department,
    p.location,
    count(*) FILTER (
        WHERE p.exit_date IS NULL OR p.exit_date > m.as_of
    )::integer AS headcount,
    count(*) FILTER (WHERE p.join_date >= m.month)::integer AS joiners,
    count(*) FILTER (WHERE p.exit_date BETWEEN m.month AND m.as_of)::integer AS leavers
FROM months m
JOIN people p
    ON p.join_date <= m.as_of AND (p.exit_date IS NULL OR p.exit_date >= m.month)
GROUP BY m.month, p.department, p.location
"""  # noqa: S608

ATTRITION_MONTHLY = f"""
WITH {MONTHS},
counts AS (
    SELECT
        m.month,
        p.department,
        count(*) FILTER (
            WHERE p.join_date <= m.month AND (p.exit_date IS NULL OR p.exit_date >= m.month)
        )::integer AS headcount_start,
        count(*) FILTER (WHERE p.exit_date BETWEEN m.month AND m.as_of)::integer AS leavers
    FROM months m
    JOIN people p
        ON p.join_date <= m.as_of AND (p.exit_date IS NULL OR p.exit_date >= m.month)
    GROUP BY m.month, p.department
)
SELECT
    month,
    department,
    headcount_start,
    leavers,
    round(leavers::numeric / NULLIF(headcount_start, 0), 4)::numeric(6, 4) AS attrition_rate
FROM counts
"""  # noqa: S608

ATTENDANCE_DAILY = """
SELECT
    a.work_date,
    a.employee_id,
    d.name AS department,
    l.name AS location,
    a.status,
    a.mode,
    a.minutes
FROM app.attendance a
JOIN app.employees e ON e.id = a.employee_id
JOIN app.departments d ON d.id = e.department_id
JOIN app.locations l ON l.id = e.location_id
"""

# A request's first day counts half when it starts in the second half, its last day half when it
# ends in the first. Weekends and the office's holidays (not optional ones) are not days of leave.
LEAVE_DAILY = """
SELECT
    series::date AS day,
    r.employee_id,
    d.name AS department,
    l.name AS location,
    t.code AS leave_type,
    t.name AS leave_name,
    t.paid,
    (1.0
        - CASE WHEN series::date = r.start_date AND r.start_half = 'second' THEN 0.5 ELSE 0 END
        - CASE WHEN series::date = r.end_date AND r.end_half = 'first' THEN 0.5 ELSE 0 END
    )::numeric(2, 1) AS amount
FROM app.leave_requests r
JOIN app.leave_types t ON t.id = r.leave_type_id
JOIN app.employees e ON e.id = r.employee_id
JOIN app.departments d ON d.id = e.department_id
JOIN app.locations l ON l.id = e.location_id
CROSS JOIN LATERAL generate_series(
    r.start_date::timestamp, r.end_date::timestamp, interval '1 day'
) AS series
WHERE r.status = 'approved' AND extract(isodow FROM series) < 6
    AND NOT EXISTS (
        SELECT 1 FROM app.holidays h
        WHERE h.location_id = e.location_id AND h.date = series::date AND NOT h.optional
    )
"""

PAYROLL_MONTHLY = """
SELECT
    to_date(s.period, 'YYYY-MM') AS month,
    d.name AS department,
    l.name AS location,
    count(DISTINCT s.employee_id)::integer AS employees,
    sum(s.gross) AS gross,
    sum(s.deductions) AS deductions,
    sum(s.net) AS net,
    sum(s.employer) AS employer,
    sum(s.gross + s.employer) AS cost
FROM app.payslips s
JOIN app.payroll_runs r ON r.id = s.run_id
JOIN app.departments d ON d.id = s.department_id
JOIN app.locations l ON l.id = s.location_id
WHERE r.status IN ('finalized', 'paid')
GROUP BY to_date(s.period, 'YYYY-MM'), d.name, l.name
"""

_ORDER = ", ".join(f"('{stage}', {number})" for number, stage in enumerate(STAGES, start=1))
HIRING_FUNNEL = f"""
WITH stages (stage, stage_order) AS (VALUES {_ORDER}),
reached AS (
    SELECT a.id, a.requisition_id, a.stage AS current_stage, s.stage, s.stage_order
    FROM app.applications a
    CROSS JOIN stages s
    LEFT JOIN stages present ON present.stage = a.stage
    LEFT JOIN stages closed ON closed.stage = a.closed_from_stage
    WHERE present.stage_order >= s.stage_order
       OR closed.stage_order >= s.stage_order
       OR EXISTS (
           SELECT 1 FROM app.application_moves mv
           WHERE mv.application_id = a.id AND mv.to_stage = s.stage
       )
)
SELECT
    q.id AS requisition_id,
    q.title AS requisition,
    d.name AS department,
    q.status AS requisition_status,
    s.stage,
    s.stage_order,
    count(r.id)::integer AS reached,
    count(r.id) FILTER (WHERE r.current_stage = s.stage)::integer AS current
FROM app.requisitions q
JOIN app.departments d ON d.id = q.department_id
CROSS JOIN stages s
LEFT JOIN reached r ON r.requisition_id = q.id AND r.stage = s.stage
GROUP BY q.id, q.title, d.name, q.status, s.stage, s.stage_order
"""  # noqa: S608

VIEWS: tuple[tuple[str, str], ...] = (
    ("employees_dim", EMPLOYEES_DIM),
    ("headcount_monthly", HEADCOUNT_MONTHLY),
    ("attrition_monthly", ATTRITION_MONTHLY),
    ("attendance_daily", ATTENDANCE_DAILY),
    ("leave_daily", LEAVE_DAILY),
    ("payroll_monthly", PAYROLL_MONTHLY),
    ("hiring_funnel", HIRING_FUNNEL),
)


def upgrade() -> None:
    """Create the views for their owner, readable by the analytics role alone."""
    for name, query in VIEWS:
        op.execute(f"CREATE VIEW analytics.{name} WITH (security_barrier) AS {query}")
        op.execute(f"ALTER VIEW analytics.{name} OWNER TO {OWNER}")
        op.execute(f"REVOKE ALL ON analytics.{name} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON analytics.{name} TO {READER}")


def downgrade() -> None:
    """Drop the views; their grants go with them."""
    for name, _ in reversed(VIEWS):
        op.execute(f"DROP VIEW analytics.{name}")
