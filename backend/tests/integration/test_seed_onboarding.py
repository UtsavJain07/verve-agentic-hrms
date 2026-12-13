"""The onboarding part of the seeded company: its templates and checklists."""

from datetime import date, timedelta
from typing import Any, LiteralString

from testkit.databases import Database, fetch_all
from verve.modules.onboarding.checklists import REVOKED_NOTE


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


def test_the_templates_cover_joiners_engineering_interns_and_leavers(company: Database) -> None:
    templates = rows(
        company,
        "SELECT t.kind, t.name, d.code, t.employment_type, t.active FROM app.checklist_templates t "
        "LEFT JOIN app.departments d ON d.id = t.department_id ORDER BY t.kind DESC, t.name",
    )
    leaving = rows(
        company,
        "SELECT tt.owner_role, tt.due_offset_days, tt.action FROM app.checklist_template_tasks tt "
        "JOIN app.checklist_templates t ON t.id = tt.template_id "
        "WHERE t.kind = 'offboarding' ORDER BY tt.sort_order",
    )

    assert templates == [
        ("onboarding", "Engineering joiners", "ENG", None, True),
        ("onboarding", "Everyone joining", None, None, True),
        ("onboarding", "Interns", None, "intern", True),
        ("offboarding", "Everyone leaving", None, None, True),
    ]
    # The leaver's own tasks by the last working day; IT turns the sign-in off the day after.
    assert max(offset for role, offset, _ in leaving if role == "employee") <= 0
    assert [(role, offset) for role, offset, action in leaving if action] == [("it", 1)]
    assert ("hr", 30, None) in leaving


def test_recent_joiners_have_onboarding_in_progress_with_some_tasks_overdue(
    company: Database, anchor: date
) -> None:
    joiners = rows(
        company,
        "SELECT e.id, e.join_date, c.anchor_date, c.status FROM app.employees e "
        "LEFT JOIN app.checklists c ON c.employee_id = e.id AND c.kind = 'onboarding' "
        "WHERE e.status = 'active' AND e.join_date BETWEEN %s AND %s ORDER BY e.id",
        anchor - timedelta(days=30),
        anchor,
    )
    overdue = rows(
        company,
        "SELECT count(*) FROM app.checklist_tasks t JOIN app.checklists c "
        "ON c.id = t.checklist_id WHERE c.status = 'active' AND t.status = 'open' "
        "AND t.due_on < %s",
        anchor,
    )
    linked = rows(
        company,
        "SELECT c.employee_id, a.employee_id FROM app.checklists c "
        "JOIN app.applications a ON a.id = c.application_id",
    )

    assert joiners
    assert all(anchor_date == join_date for _, join_date, anchor_date, _ in joiners)
    assert {status for *_, status in joiners} <= {"active", "completed"}
    assert overdue[0][0] > 0
    assert all(checklist_person == hired for checklist_person, hired in linked)


def test_leavers_have_offboarding_and_recent_ones_are_signed_off(
    company: Database, anchor: date
) -> None:
    on_notice = rows(
        company,
        "SELECT e.exit_date, c.anchor_date, c.status FROM app.employees e "
        "JOIN app.checklists c ON c.employee_id = e.id AND c.kind = 'offboarding' "
        "WHERE e.status = 'notice'",
    )
    notice_count = rows(company, "SELECT count(*) FROM app.employees WHERE status = 'notice'")
    left = rows(
        company,
        "SELECT c.status, t.status, t.done_by, t.note FROM app.employees e "
        "JOIN app.checklists c ON c.employee_id = e.id AND c.kind = 'offboarding' "
        "JOIN app.checklist_tasks t ON t.checklist_id = c.id AND t.action = 'revoke_access' "
        "WHERE e.status = 'exited' AND e.exit_date >= %s",
        anchor - timedelta(days=60),
    )

    assert len(on_notice) == notice_count[0][0]
    assert all(exit_date == anchor_date for exit_date, anchor_date, _ in on_notice)
    assert all(status == "active" for *_, status in on_notice)
    assert left
    assert set(left) == {("completed", "done", None, REVOKED_NOTE)}


def test_the_part_writes_rows_only(company: Database) -> None:
    events = rows(
        company,
        "SELECT count(*) FROM app.domain_events WHERE topic LIKE 'checklist.%%'",
    )
    audits = rows(
        company,
        "SELECT count(*) FROM audit.audit_log WHERE action LIKE 'checklist%%'",
    )

    assert (events, audits) == ([(0,)], [(0,)])
