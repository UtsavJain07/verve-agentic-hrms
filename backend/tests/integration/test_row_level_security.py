"""Row-level security as the app role sees it, with the context set the way every request sets it.

The seeded company is copied once for this module; every statement runs in a transaction that is
rolled back, so the tests share the copy without changing it.
"""

import re
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any, Final

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from psycopg.errors import CheckViolation
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    sessions_on,
    user_context,
    visible_rows,
)
from verve.core.clock import FrozenClock
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url, make_session_factory, sqlalchemy_url, transaction
from verve.core.ids import IdFactory
from verve.core.rls import BREAK_GLASS_ON, enable_break_glass, system_role
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
PROBE_EMPLOYEE: Final = uuid.UUID("01900000-0000-7000-8000-000000000001")

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = it was refused.
WRITES: Final = {
    "users: hire a user": (
        "INSERT INTO app.users (email, role, is_active, created_at, updated_at, version) "
        "VALUES ('probe.user@example.com', 'employee', true, now(), now(), 1)",
        "DDDRRR",
    ),
    # Not even Priya: Priya's own row holds Priya's role.
    "users: change Priya's user": (
        "UPDATE app.users SET role = role WHERE id = :priya_user",
        "NNNNRR",
    ),
    "users: change Kabir's user": (
        "UPDATE app.users SET version = version WHERE id = :kabir_user",
        "NNNNRR",
    ),
    "users: delete a user": ("DELETE FROM app.users WHERE id = :priya_user", "NNNNNN"),
    "refresh tokens: issue one": (
        "INSERT INTO app.refresh_tokens (user_id, family_id, token_hash, issued_at, expires_at) "
        "VALUES (:priya_user, uuidv7(), sha256('probe'::bytea), now(), now() + interval '1 day')",
        "DDDDDR",
    ),
    "refresh tokens: revoke Priya's": (
        "UPDATE app.refresh_tokens SET revoked_at = now(), revoked_reason = 'admin' "
        "WHERE user_id = :priya_user",
        "NNNNNR",
    ),
    "refresh tokens: delete Priya's": (
        "DELETE FROM app.refresh_tokens WHERE user_id = :priya_user",
        "NNNNNR",
    ),
    "idempotency keys: claim one for Priya": (
        "INSERT INTO app.idempotency_keys (user_id, key, method, path, request_hash, created_at) "
        "VALUES (:priya_user, 'second', 'POST', '/people', sha256('probe'::bytea), now())",
        "DRDDDD",
    ),
    "idempotency keys: store Priya's response": (
        "UPDATE app.idempotency_keys SET response_status = 201 WHERE user_id = :priya_user",
        "NRNNNN",
    ),
    # The nightly pruning removes old keys as the system.
    "idempotency keys: delete Priya's": (
        "DELETE FROM app.idempotency_keys WHERE user_id = :priya_user",
        "NRNNNR",
    ),
    "departments: create one": (
        "INSERT INTO app.departments (name, code, hue, created_at, updated_at, version) "
        "VALUES ('Probe', 'PRB', 0, now(), now(), 1)",
        "DDDRRR",
    ),
    "departments: rename one": (
        "UPDATE app.departments SET version = version WHERE id = :department",
        "NNNRRR",
    ),
    "departments: delete one": ("DELETE FROM app.departments WHERE id = :department", "NNNNNN"),
    "locations: open one": (
        "INSERT INTO app.locations (name, city, state_code, timezone, created_at, updated_at, "
        "version) VALUES ('Probe Office', 'Kochi', 'KL', 'Asia/Kolkata', now(), now(), 1)",
        "DDDRRR",
    ),
    "locations: rename one": (
        "UPDATE app.locations SET version = version WHERE id = :location",
        "NNNRRR",
    ),
    "locations: close one": ("DELETE FROM app.locations WHERE id = :location", "NNNNNN"),
    "employees: hire someone": (
        "INSERT INTO app.employees (code, first_name, last_name, work_email, title, grade, "
        "department_id, location_id, employment_type, status, join_date, tile_color, "
        "created_at, updated_at, version) VALUES ('EMP-9998', 'Second', 'Probe', "
        "'second.probe@example.com', 'Analyst', 'L2', :department, :location, 'full_time', "
        "'active', '2026-10-26', '#000000', now(), now(), 1)",
        "DDDRRR",
    ),
    "employees: change Priya's record": (
        "UPDATE app.employees SET title = title WHERE id = :priya_employee",
        "NNNRRR",
    ),
    "employees: delete someone": (
        "DELETE FROM app.employees WHERE id = :probe_employee",
        "NNNNNN",
    ),
    "private records: create one": (
        "INSERT INTO app.employee_private (employee_id, created_at, updated_at, version) "
        "VALUES (:probe_employee, now(), now(), 1)",
        "DDDRRR",
    ),
    "private records: change Priya's": (
        "UPDATE app.employee_private SET version = version WHERE employee_id = :priya_employee",
        "NRNRRR",
    ),
    "private records: delete Priya's": (
        "DELETE FROM app.employee_private WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    "pay: add a revision for Priya": (
        "INSERT INTO app.compensations (employee_id, effective_from, annual_ctc, currency, "
        "reason, created_at, updated_at, version) VALUES (:priya_employee, '2030-01-01', "
        "100000, 'INR', 'Probe', now(), now(), 1)",
        "DDDRDR",
    ),
    "pay: change Priya's": (
        "UPDATE app.compensations SET reason = reason WHERE employee_id = :priya_employee",
        "DDDDDD",
    ),
    "pay: delete Priya's": (
        "DELETE FROM app.compensations WHERE employee_id = :priya_employee",
        "DDDDDD",
    ),
    "job history: add a change for Priya": (
        "INSERT INTO app.job_history (employee_id, effective_from, department_id, title, grade, "
        "location_id, reason, created_at, updated_at, version) VALUES (:priya_employee, "
        "'2030-01-01', :department, 'Probe', 'L3', :location, 'transfer', now(), now(), 1)",
        "DDDRRR",
    ),
    "job history: change Priya's": (
        "UPDATE app.job_history SET title = title WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    "job history: delete Priya's": (
        "DELETE FROM app.job_history WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    "hierarchy: add a link": (
        "INSERT INTO app.reporting_closure (ancestor_id, descendant_id, depth) "
        "VALUES (:kabir_employee, :priya_employee, 9)",
        "DDDRRR",
    ),
    "hierarchy: change a link": (
        "UPDATE app.reporting_closure SET depth = depth WHERE descendant_id = :priya_employee",
        "NNNNNN",
    ),
    "hierarchy: remove a link": (
        "DELETE FROM app.reporting_closure "
        "WHERE ancestor_id = :priya_employee AND descendant_id = :priya_employee",
        "NNNRRR",
    ),
    "audit: record an event in one's own name": (
        "INSERT INTO audit.audit_log (at, actor_user_id, channel, action, entity_type) "
        "VALUES (now(), app.current_user_id(), 'ui', 'probe.checked', 'probe')",
        "DRRRRR",
    ),
    "audit: record an event in Kabir's name": (
        "INSERT INTO audit.audit_log (at, actor_user_id, channel, action, entity_type) "
        "VALUES (now(), :kabir_user, 'ui', 'probe.checked', 'probe')",
        "DDDDRR",
    ),
    "audit: write a chain column": (
        "INSERT INTO audit.audit_log (at, channel, action, entity_type, prev_hash) "
        "VALUES (now(), 'system', 'probe.checked', 'probe', sha256('probe'::bytea))",
        "DDDDDD",
    ),
    "audit: change an event": ("UPDATE audit.audit_log SET action = action", "DDDDDD"),
    "audit: delete an event": ("DELETE FROM audit.audit_log", "DDDDDD"),
    "events: record one": (
        "INSERT INTO app.domain_events (topic, aggregate_type, aggregate_id, payload, "
        "occurred_at) VALUES ('leave.requested', 'leave_request', uuidv7(), '{}', now())",
        "DDDDDR",
    ),
    "events: publish them": ("UPDATE app.domain_events SET published_at = now()", "NNNNNR"),
    "events: prune them": ("DELETE FROM app.domain_events", "NNNNNR"),
    "notifications: notify Priya": (
        "INSERT INTO app.notifications (user_id, kind, title, body, created_at) "
        "VALUES (:priya_user, 'leave.decided', 'Probe', 'Probe', now())",
        "DDDDDR",
    ),
    "notifications: mark Priya's read": (
        "UPDATE app.notifications SET read_at = now() WHERE user_id = :priya_user",
        "NRNNNR",
    ),
    # Only `read_at` may change, whoever asks.
    "notifications: rewrite Priya's": (
        "UPDATE app.notifications SET title = 'Changed' WHERE user_id = :priya_user",
        "DDDDDD",
    ),
    "notifications: delete Priya's": (
        "DELETE FROM app.notifications WHERE user_id = :priya_user",
        "NNNNNN",
    ),
    "email preferences: set Kabir's": (
        "INSERT INTO app.notification_preferences (user_id, created_at, updated_at, version) "
        "VALUES (:kabir_user, now(), now(), 1)",
        "DDDDRR",
    ),
    "email preferences: change Priya's": (
        "UPDATE app.notification_preferences SET email_kinds = '{}' WHERE user_id = :priya_user",
        "NRNNNR",
    ),
    "email outbox: send one": (
        "INSERT INTO app.email_outbox (to_address, subject, body_text, kind, created_at) "
        "VALUES ('probe@example.com', 'Probe', 'Probe', 'leave.decided', now())",
        "DDDDDR",
    ),
    "email outbox: change one": ("UPDATE app.email_outbox SET subject = subject", "DDDDDD"),
    "email outbox: delete one": ("DELETE FROM app.email_outbox", "DDDDDD"),
    "holidays: add one": (
        "INSERT INTO app.holidays (location_id, date, name, optional, created_at, updated_at, "
        "version) VALUES (:location, '2030-01-01', 'Probe Day', false, now(), now(), 1)",
        "DDDRDR",
    ),
    "holidays: rename one": (
        "UPDATE app.holidays SET name = name WHERE location_id = :location",
        "NNNRNR",
    ),
    "holidays: remove one": (
        "DELETE FROM app.holidays WHERE location_id = :location",
        "NNNRNR",
    ),
    "attendance: clock Priya in": (
        "INSERT INTO app.attendance (employee_id, work_date, status, check_in, mode, source, "
        "created_at, updated_at, version) VALUES (:priya_employee, '2030-01-01', 'present', "
        "now(), 'office', 'web', now(), now(), 1)",
        "DRDDDR",
    ),
    "attendance: change Priya's days": (
        "UPDATE app.attendance SET note = note WHERE employee_id = :priya_employee",
        "NRNNNR",
    ),
    "attendance: delete Priya's days": (
        "DELETE FROM app.attendance WHERE employee_id = :priya_employee",
        "NNNNNR",
    ),
    "corrections: ask for one for Priya": (
        "INSERT INTO app.regularisations (employee_id, work_date, requested, reason, status, "
        "created_at, updated_at, version) VALUES (:priya_employee, '2030-01-02', '{}', "
        "'Probe', 'pending', now(), now(), 1)",
        "DRDDDR",
    ),
    "corrections: change Priya's": (
        "UPDATE app.regularisations SET reason = reason WHERE employee_id = :priya_employee",
        "NRNNNR",
    ),
    "corrections: delete Priya's": (
        "DELETE FROM app.regularisations WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    "leave types: add one": (
        "INSERT INTO app.leave_types (code, name, annual_quota, accrual, carry_forward_cap, "
        "encashable, half_day_allowed, paid, allow_negative, active, created_at, updated_at, "
        "version) VALUES ('PRB', 'Probe leave', 1, 'upfront', 0, false, true, true, false, "
        "true, now(), now(), 1)",
        "DDDRDR",
    ),
    "leave types: change one": (
        "UPDATE app.leave_types SET name = name WHERE id = :leave_type",
        "NNNRNR",
    ),
    "leave types: delete one": ("DELETE FROM app.leave_types WHERE id = :leave_type", "NNNNNN"),
    # HR adjusts in its own name; every other entry is the system's.
    "ledger: credit Priya": (
        "INSERT INTO app.leave_ledger (employee_id, leave_type_id, entry_type, days, period, "
        "created_at) VALUES (:priya_employee, :leave_type, 'adjust', 1, '2026-10', now())",
        "DDDRDR",
    ),
    "ledger: change Priya's entries": (
        "UPDATE app.leave_ledger SET note = note WHERE employee_id = :priya_employee",
        "DDDDDD",
    ),
    "ledger: delete Priya's entries": (
        "DELETE FROM app.leave_ledger WHERE employee_id = :priya_employee",
        "DDDDDD",
    ),
    "balance locks: add one": (
        "INSERT INTO app.leave_locks (employee_id) VALUES (:probe_employee)",
        "DDDRRR",
    ),
    "balance locks: take Priya's": (
        "UPDATE app.leave_locks SET employee_id = employee_id WHERE employee_id = :priya_employee",
        "NNNNNR",
    ),
    "balance locks: delete Priya's": (
        "DELETE FROM app.leave_locks WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    # Applying: yourself, your subtree (Arjun for Priya), HR and admins for anyone.
    "leave: apply for Priya": (
        "INSERT INTO app.leave_requests (code, employee_id, leave_type_id, start_date, "
        "end_date, start_half, end_half, days, reason, status, created_at, updated_at, version) "
        "VALUES ('LV-9999', :priya_employee, :leave_type, '2030-01-07', '2030-01-07', 'first', "
        "'second', 1, 'Probe', 'pending', now(), now(), 1)",
        "DRRRRR",
    ),
    "leave: change Priya's requests": (
        "UPDATE app.leave_requests SET reason = reason WHERE employee_id = :priya_employee",
        "NNNNNR",
    ),
    "leave: delete Priya's requests": (
        "DELETE FROM app.leave_requests WHERE employee_id = :priya_employee",
        "NNNNNN",
    ),
    "availability: publish a request": (
        "INSERT INTO app.availability (request_id, employee_id, starts_on, ends_on, "
        "half_day_start, half_day_end, status) VALUES (:closed_request, :priya_employee, "
        "'2030-01-07', '2030-01-07', false, false, 'pending')",
        "DDDDDR",
    ),
    "availability: change Priya's": (
        "UPDATE app.availability SET status = status WHERE employee_id = :priya_employee",
        "NNNNNR",
    ),
    "availability: remove Priya's": (
        "DELETE FROM app.availability WHERE employee_id = :priya_employee",
        "NNNNNR",
    ),
    "approvals: open one": (
        "INSERT INTO app.approvals (subject_type, subject_id, kind, requested_by, "
        "approver_rule, approver_id, status, due_at, created_at, updated_at, version) "
        "VALUES ('leave_request', uuidv7(), 'business', :priya_employee, 'manager', "
        ":arjun_employee, 'pending', now(), now(), now(), 1)",
        "DDDDDR",
    ),
    "approvals: decide Priya's": (
        "UPDATE app.approvals SET status = status WHERE requested_by = :priya_employee",
        "NNNNNR",
    ),
    "approvals: delete Priya's": (
        "DELETE FROM app.approvals WHERE requested_by = :priya_employee",
        "NNNNNN",
    ),
}

ALL: Final = "true"
NONE: Final = "false"
THEIR_USER: Final = "id = %(user)s"
THEIR_ROWS: Final = "user_id = %(user)s"
THEIR_RECORD: Final = "employee_id = %(employee)s"
THEIR_SUBTREE: Final = (
    "employee_id IN (SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = "
    "%(employee)s)"
)
THEIR_APPROVALS: Final = "requested_by = %(employee)s OR approver_id = %(employee)s"
BUSINESS_OR_THEIR_PROPOSALS: Final = "kind = 'business' OR requested_by = %(employee)s"
# The assistant's conversations, runs and proposals are their asker's; admins read them all.
ASKER_AND_ADMINS: Final = {"nobody": NONE, "kabir": ALL, "system": ALL} | dict.fromkeys(
    ("priya", "arjun", "meera"), THEIR_ROWS
)
SIGNED_IN_SEE_ALL: Final = {"nobody": NONE} | dict.fromkeys(WHO[1:], ALL)
PEOPLE_ADMINS_SEE_ALL: Final = {"meera": ALL, "kabir": ALL, "system": ALL}
SELF_SUBTREE_OR_PEOPLE_ADMINS: Final = {
    "nobody": NONE,
    "priya": THEIR_SUBTREE,
    "arjun": THEIR_SUBTREE,
} | PEOPLE_ADMINS_SEE_ALL
ONLY_THE_SYSTEM: Final = dict.fromkeys(WHO[:-1], NONE) | {"system": ALL}
HR_ONLY: Final = dict.fromkeys(WHO, NONE) | {"meera": ALL, "system": ALL}
FINAL_RUNS: Final = "SELECT id FROM app.payroll_runs WHERE status IN ('finalized', 'paid')"
THEIR_FINAL_PAYSLIPS: Final = f"employee_id = %(employee)s AND run_id IN ({FINAL_RUNS})"
# Built only from this module's constants; nothing here comes from input.
THEIR_FINAL_PAYSLIP_LINES: Final = (
    f"payslip_id IN (SELECT id FROM app.payslips WHERE {THEIR_FINAL_PAYSLIPS})"  # noqa: S608
)
THEIR_SUBTREE_GOALS: Final = f"goal_id IN (SELECT id FROM app.goals WHERE {THEIR_SUBTREE})"  # noqa: S608
# Calibration: strictly below them in the hierarchy, never themselves.
BELOW_THEM: Final = (
    "employee_id IN (SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = "
    "%(employee)s AND depth > 0)"
)
# A published post whose audience includes them, or one they wrote.
THEIR_POSTS: Final = (
    "author_id = %(user)s OR (status = 'published' AND (audience = 'everyone' "
    "OR (audience = 'departments' AND (SELECT department_id FROM app.employees "
    "WHERE id = %(employee)s) = ANY (audience_ids)) "
    "OR (audience = 'locations' AND (SELECT location_id FROM app.employees "
    "WHERE id = %(employee)s) = ANY (audience_ids))))"
)
# Recruiting: an approved job is everyone's to read, and a job of theirs is theirs in any status.
# Its applications, candidates, moves, interviews and seats are its hiring manager's; a panelist
# reads their own seats, and the interviews and applications they sit on.
APPROVED_OR_THEIR_JOBS: Final = (
    "status IN ('open', 'on_hold', 'closed') OR hiring_manager_id = %(employee)s"
)
ON_THEIR_JOBS: Final = (
    "requisition_id IN (SELECT id FROM app.requisitions WHERE hiring_manager_id = %(employee)s)"
)
THEIR_SEATS: Final = f"{THEIR_RECORD} OR {ON_THEIR_JOBS}"
THEIR_INTERVIEWS: Final = (
    f"{ON_THEIR_JOBS} OR id IN (SELECT interview_id FROM app.interview_panelists "  # noqa: S608
    f"WHERE {THEIR_RECORD})"
)
THEIR_APPLICATIONS: Final = (
    f"{ON_THEIR_JOBS} OR id IN (SELECT application_id FROM app.interview_panelists "  # noqa: S608
    f"WHERE {THEIR_RECORD})"
)
THEIR_CANDIDATES: Final = (
    f"id IN (SELECT candidate_id FROM app.applications WHERE {THEIR_APPLICATIONS})"  # noqa: S608
)
THEIR_MOVES: Final = (
    f"application_id IN (SELECT id FROM app.applications WHERE {THEIR_APPLICATIONS})"  # noqa: S608
)
# A scorecard is its writer's. The others of an application are read only without an open seat
# on it (a seat on a cancelled interview is not open), HR and admins included: by HR and admins,
# by the job's hiring manager, and by a panelist who submitted theirs.
OPEN_SEAT: Final = (
    "application_id IN (SELECT p.application_id FROM app.interview_panelists p "
    "JOIN app.interviews i ON i.id = p.interview_id WHERE p.employee_id = %(employee)s "
    "AND p.submitted_at IS NULL AND i.status <> 'cancelled')"
)
SUBMITTED_SEAT: Final = (
    "application_id IN (SELECT application_id FROM app.interview_panelists "
    "WHERE employee_id = %(employee)s AND submitted_at IS NOT NULL)"
)
THEIR_SCORECARDS: Final = (
    f"interviewer_id = %(employee)s OR (NOT {OPEN_SEAT} AND ({ON_THEIR_JOBS} OR {SUBMITTED_SEAT}))"
)
ALL_UNLESS_SEATED: Final = f"interviewer_id = %(employee)s OR NOT {OPEN_SEAT}"
THEIR_RATINGS: Final = f"scorecard_id IN (SELECT id FROM app.scorecards WHERE {THEIR_SCORECARDS})"  # noqa: S608
RATINGS_UNLESS_SEATED: Final = (
    f"scorecard_id IN (SELECT id FROM app.scorecards WHERE {ALL_UNLESS_SEATED})"  # noqa: S608
)
# Screening: a resume's profile and guard check are read with the resume; a job's rubrics,
# screening batches and screenings by HR, admins and its hiring manager; scores and evidence with
# their screening.
WITH_THEIR_RESUMES: Final = f"resume_id IN (SELECT id FROM app.resumes WHERE {THEIR_MOVES})"  # noqa: S608
THEIR_SCREENING_ROWS: Final = (
    f"screening_id IN (SELECT id FROM app.screenings WHERE {ON_THEIR_JOBS})"  # noqa: S608
)
ON_THEIR_JOBS_OR_PEOPLE_ADMINS: Final = {
    "nobody": NONE,
    "priya": ON_THEIR_JOBS,
    "arjun": ON_THEIR_JOBS,
} | PEOPLE_ADMINS_SEE_ALL
IN_THEIR_CHECKLISTS: Final = (
    f"checklist_id IN (SELECT id FROM app.checklists WHERE {THEIR_SUBTREE})"  # noqa: S608
)


def in_audience(role: str, table: str) -> str:
    """Return the condition "someone of `role` is in the audience `table`'s ACL arrays name"."""
    # Built only from this module's constants; nothing here comes from input.
    return (
        f"(cardinality({table}.acl_roles) = 0 OR '{role}' = ANY ({table}.acl_roles)) "  # noqa: S608
        f"AND (cardinality({table}.acl_departments) = 0 OR (SELECT department_id "
        f"FROM app.employees WHERE id = %(employee)s) = ANY ({table}.acl_departments)) "
        f"AND (cardinality({table}.acl_locations) = 0 OR (SELECT location_id "
        f"FROM app.employees WHERE id = %(employee)s) = ANY ({table}.acl_locations))"
    )


# Knowledge: HR and admins manage it and see everything; anyone else reads a listed document,
# its published versions and their passages when they are in the audience.
KNOWLEDGE_MANAGERS: Final = {"meera": ALL, "kabir": ALL, "system": ALL}
ROLE_OF: Final = {"priya": "employee", "arjun": "manager"}
LISTED_FOR: Final = {
    who: f"listed AND {in_audience(role, 'documents')}" for who, role in ROLE_OF.items()
}
# Which rows each of WHO sees, as a condition the owner (who bypasses the policies) can count.
READS: Final = {
    "app.users": {"nobody": NONE, "priya": THEIR_USER, "arjun": THEIR_USER} | PEOPLE_ADMINS_SEE_ALL,
    "app.refresh_tokens": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    # The system sees them only to prune them.
    "app.idempotency_keys": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "app.departments": SIGNED_IN_SEE_ALL,
    "app.locations": SIGNED_IN_SEE_ALL,
    "app.employees": SIGNED_IN_SEE_ALL,
    "app.reporting_closure": SIGNED_IN_SEE_ALL,
    "app.employee_private": {"nobody": NONE, "priya": THEIR_SUBTREE, "arjun": THEIR_SUBTREE}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.job_history": {"nobody": NONE, "priya": THEIR_SUBTREE, "arjun": THEIR_SUBTREE}
    | PEOPLE_ADMINS_SEE_ALL,
    # Pay: yourself or HR; managers never, admins only in a break-glass read.
    "app.compensations": {
        "nobody": NONE,
        "priya": THEIR_RECORD,
        "arjun": THEIR_RECORD,
        "meera": ALL,
        "kabir": THEIR_RECORD,
        "system": ALL,
    },
    "audit.audit_log": {"nobody": NONE, "priya": NONE, "arjun": NONE} | PEOPLE_ADMINS_SEE_ALL,
    "app.domain_events": ONLY_THE_SYSTEM,
    "app.notifications": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "app.notification_preferences": {"nobody": NONE, "system": ALL}
    | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "app.email_outbox": ONLY_THE_SYSTEM | {"kabir": ALL},
    "app.holidays": SIGNED_IN_SEE_ALL,
    "app.attendance": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.regularisations": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.leave_types": SIGNED_IN_SEE_ALL,
    "app.leave_ledger": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.leave_locks": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.leave_requests": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    # Who is out is public to everyone signed in; the request behind it is not.
    "app.availability": SIGNED_IN_SEE_ALL,
    # HR and admins see every business approval, but a proposed action only when it is theirs.
    "app.approvals": {"nobody": NONE, "priya": THEIR_APPROVALS, "arjun": THEIR_APPROVALS}
    | dict.fromkeys(("meera", "kabir"), BUSINESS_OR_THEIR_PROPOSALS)
    | {"system": ALL},
    # Payroll: templates are public; runs are HR's until final; pay is the person's or HR's.
    "app.salary_structures": SIGNED_IN_SEE_ALL,
    "app.payroll_runs": dict.fromkeys(PERSONAS, "status IN ('finalized', 'paid')")
    | {"nobody": NONE, "meera": ALL, "system": ALL},
    "app.payroll_run_totals": HR_ONLY,
    "app.payroll_anomalies": HR_ONLY,
    "app.payslips": dict.fromkeys(PERSONAS, THEIR_FINAL_PAYSLIPS)
    | {"nobody": NONE, "meera": ALL, "system": ALL},
    "app.payslip_lines": dict.fromkeys(PERSONAS, THEIR_FINAL_PAYSLIP_LINES)
    | {"nobody": NONE, "meera": ALL, "system": ALL},
    "app.bank_change_requests": dict.fromkeys(PERSONAS, THEIR_RECORD)
    | {"nobody": NONE, "meera": ALL, "system": ALL},
    # Talent: the ladder and cycles are public; goals and reviews follow the hierarchy.
    "app.grades": SIGNED_IN_SEE_ALL,
    "app.review_cycles": SIGNED_IN_SEE_ALL,
    "app.goals": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.key_results": {
        "nobody": NONE,
        "priya": THEIR_SUBTREE_GOALS,
        "arjun": THEIR_SUBTREE_GOALS,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.reviews": {
        "nobody": NONE,
        "priya": f"({THEIR_SUBTREE}) OR reviewer_id = %(employee)s",
        "arjun": f"({THEIR_SUBTREE}) OR reviewer_id = %(employee)s",
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.ninebox_placements": {
        "nobody": NONE,
        "priya": BELOW_THEM,
        "arjun": BELOW_THEM,
        "meera": "employee_id <> %(employee)s",
        "kabir": "employee_id <> %(employee)s",
        "system": ALL,
    },
    "app.announcements": {"nobody": NONE, "priya": THEIR_POSTS, "arjun": THEIR_POSTS}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.announcement_reactions": {"nobody": NONE, "system": ALL}
    | dict.fromkeys(PERSONAS, THEIR_ROWS),
    # Recruiting: HR, admins and the system read every row; the rest follow their jobs and seats.
    "app.requisitions": {
        "nobody": NONE,
        "priya": APPROVED_OR_THEIR_JOBS,
        "arjun": APPROVED_OR_THEIR_JOBS,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.interview_panelists": {"nobody": NONE, "priya": THEIR_SEATS, "arjun": THEIR_SEATS}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.interviews": {"nobody": NONE, "priya": THEIR_INTERVIEWS, "arjun": THEIR_INTERVIEWS}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.applications": {"nobody": NONE, "priya": THEIR_APPLICATIONS, "arjun": THEIR_APPLICATIONS}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.candidates": {"nobody": NONE, "priya": THEIR_CANDIDATES, "arjun": THEIR_CANDIDATES}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.application_moves": {"nobody": NONE, "priya": THEIR_MOVES, "arjun": THEIR_MOVES}
    | PEOPLE_ADMINS_SEE_ALL,
    # A resume is read with its application, as its moves are; its file only by the system.
    "app.resumes": {"nobody": NONE, "priya": THEIR_MOVES, "arjun": THEIR_MOVES}
    | PEOPLE_ADMINS_SEE_ALL,
    "app.files": ONLY_THE_SYSTEM,
    # Nobody with an open seat on the application, HR included, reads its other scorecards.
    "app.scorecards": {
        "nobody": NONE,
        "priya": THEIR_SCORECARDS,
        "arjun": THEIR_SCORECARDS,
        "meera": ALL_UNLESS_SEATED,
        "kabir": ALL_UNLESS_SEATED,
        "system": ALL,
    },
    "app.scorecard_ratings": {
        "nobody": NONE,
        "priya": THEIR_RATINGS,
        "arjun": THEIR_RATINGS,
        "meera": RATINGS_UNLESS_SEATED,
        "kabir": RATINGS_UNLESS_SEATED,
        "system": ALL,
    },
    "app.resume_profiles": {
        "nobody": NONE,
        "priya": WITH_THEIR_RESUMES,
        "arjun": WITH_THEIR_RESUMES,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.resume_guard_checks": {
        "nobody": NONE,
        "priya": WITH_THEIR_RESUMES,
        "arjun": WITH_THEIR_RESUMES,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.job_rubrics": ON_THEIR_JOBS_OR_PEOPLE_ADMINS,
    "app.screening_batches": ON_THEIR_JOBS_OR_PEOPLE_ADMINS,
    "app.screenings": ON_THEIR_JOBS_OR_PEOPLE_ADMINS,
    "app.screening_scores": {
        "nobody": NONE,
        "priya": THEIR_SCREENING_ROWS,
        "arjun": THEIR_SCREENING_ROWS,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    "app.screening_evidence": {
        "nobody": NONE,
        "priya": THEIR_SCREENING_ROWS,
        "arjun": THEIR_SCREENING_ROWS,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    # Fairness audits are HR's and admins'.
    "app.fairness_audits": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "app.fairness_pairs": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    # Offers carry pay: HR's only.
    "app.offer_templates": HR_ONLY,
    "app.offers": HR_ONLY,
    # Onboarding: the templates are HR's and admins'. A checklist and its tasks follow the
    # person's subtree, as attendance does.
    "app.checklist_templates": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "app.checklist_template_tasks": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "app.checklists": SELF_SUBTREE_OR_PEOPLE_ADMINS,
    "app.checklist_tasks": {
        "nobody": NONE,
        "priya": IN_THEIR_CHECKLISTS,
        "arjun": IN_THEIR_CHECKLISTS,
    }
    | PEOPLE_ADMINS_SEE_ALL,
    # The AI layer: the model-call ledger is HR's and admins'; the embedding cache is the
    # system's alone; an answer is its asker's.
    "ai.llm_calls": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "ai.embedding_cache": ONLY_THE_SYSTEM,
    "ai.rag_answers": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "ai.agent_threads": ASKER_AND_ADMINS,
    "ai.agent_runs": ASKER_AND_ADMINS,
    "ai.agent_messages": ASKER_AND_ADMINS,
    "ai.agent_events": ASKER_AND_ADMINS,
    "ai.agent_actions": ASKER_AND_ADMINS,
    # Feedback on the assistant is also HR's to read.
    "ai.agent_feedback": {"nobody": NONE, "priya": THEIR_ROWS, "arjun": THEIR_ROWS}
    | PEOPLE_ADMINS_SEE_ALL,
    # A data question is its asker's, and HR's and admins' to review; a pin is its owner's.
    "ai.analytics_queries": {"nobody": NONE, "priya": THEIR_ROWS, "arjun": THEIR_ROWS}
    | PEOPLE_ADMINS_SEE_ALL,
    "ai.guardrail_events": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    # Evaluation runs and their results: HR and admins read them (`ai.quality.read`).
    "ai.eval_runs": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "ai.eval_results": dict.fromkeys(WHO, NONE) | PEOPLE_ADMINS_SEE_ALL,
    "app.personal_access_tokens": {"nobody": NONE, "system": ALL}
    | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "ai.mcp_calls": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "ai.mcp_actions": ASKER_AND_ADMINS,
    "app.analytics_pins": {"nobody": NONE, "system": ALL} | dict.fromkeys(PERSONAS, THEIR_ROWS),
    "app.documents": {"nobody": NONE} | LISTED_FOR | KNOWLEDGE_MANAGERS,
    "app.document_versions": {"nobody": NONE}
    | {
        who: f"status = 'published' AND document_id IN "  # noqa: S608
        f"(SELECT id FROM app.documents WHERE {listed})"
        for who, listed in LISTED_FOR.items()
    }
    | KNOWLEDGE_MANAGERS,
    "app.document_chunks": {"nobody": NONE}
    | {
        who: f"published AND {in_audience(role, 'document_chunks')}"
        for who, role in ROLE_OF.items()
    }
    | KNOWLEDGE_MANAGERS,
}


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company with a session and an idempotency key for each persona."""
    copy = copy_database(admin_url, roles, company_template.name)
    for principal in persona_principals(copy.owner_url).values():
        _add_session_and_key(copy.owner_url, principal)
        _notify(copy.owner_url, principal)
    _hire_probe_employee(copy.owner_url)
    _add_messages_and_corrections(copy.owner_url, persona_principals(copy.owner_url))
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def principals(secured: Database) -> dict[Persona, Principal]:
    return persona_principals(secured.owner_url)


@pytest.fixture(scope="module")
def contexts(principals: dict[Persona, Principal]) -> dict[str, RequestContext | None]:
    personas = {who: user_context(principals[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


@pytest.fixture(scope="module")
def ids(secured: Database, principals: dict[Persona, Principal]) -> dict[str, Any]:
    ((department, location),) = fetch_all(
        secured.owner_url,
        "SELECT department_id, location_id FROM app.employees WHERE id = %s",
        (principals[Persona.PRIYA].employee_id,),
    )
    ((leave_type,),) = fetch_all(secured.owner_url, "SELECT id FROM app.leave_types LIMIT 1")
    # A request that was turned down or withdrawn, so it has no availability row.
    ((closed_request,),) = fetch_all(
        secured.owner_url,
        "SELECT id FROM app.leave_requests WHERE status IN ('rejected', 'cancelled') LIMIT 1",
    )
    return {
        "priya_user": principals[Persona.PRIYA].user_id,
        "priya_employee": principals[Persona.PRIYA].employee_id,
        "arjun_employee": principals[Persona.ARJUN].employee_id,
        "kabir_user": principals[Persona.KABIR].user_id,
        "kabir_employee": principals[Persona.KABIR].employee_id,
        "probe_employee": PROBE_EMPLOYEE,
        "department": department,
        "location": location,
        "leave_type": leave_type,
        "closed_request": closed_request,
    }


def _add_session_and_key(owner_url: str, principal: Principal) -> None:
    with psycopg.connect(libpq_url(owner_url)) as conn:
        conn.execute(
            "INSERT INTO app.refresh_tokens (user_id, family_id, token_hash, issued_at, "
            "expires_at) VALUES (%s, uuidv7(), sha256(%s::text::bytea), now(), "
            "now() + interval '1 day')",
            (principal.user_id, str(principal.user_id)),
        )
        conn.execute(
            "INSERT INTO app.idempotency_keys (user_id, key, method, path, request_hash, "
            "created_at) VALUES (%s, 'first', 'POST', '/people', sha256('probe'::bytea), now())",
            (principal.user_id,),
        )


def _notify(owner_url: str, principal: Principal) -> None:
    with psycopg.connect(libpq_url(owner_url)) as conn:
        conn.execute(
            "INSERT INTO app.notifications (user_id, kind, title, body, created_at) "
            "VALUES (%s, 'leave.decided', 'Probe', 'Probe', now())",
            (principal.user_id,),
        )


def _add_messages_and_corrections(owner_url: str, principals: dict[Persona, Principal]) -> None:
    """Rows the seed leaves empty: an event, an email, Priya's preferences and correction."""
    priya = principals[Persona.PRIYA]
    with psycopg.connect(libpq_url(owner_url)) as conn:
        conn.execute(
            "INSERT INTO app.domain_events (topic, aggregate_type, aggregate_id, payload, "
            "occurred_at) VALUES ('leave.requested', 'leave_request', uuidv7(), '{}', now())"
        )
        conn.execute(
            "INSERT INTO app.email_outbox (to_address, subject, body_text, kind, created_at) "
            "VALUES ('priya.nair@example.com', 'Probe', 'Probe', 'leave.decided', now())"
        )
        conn.execute(
            "INSERT INTO app.notification_preferences (user_id, created_at, updated_at, version) "
            "VALUES (%s, now(), now(), 1)",
            (priya.user_id,),
        )
        conn.execute(
            "INSERT INTO app.regularisations (employee_id, work_date, requested, reason, status, "
            "created_at, updated_at, version) VALUES (%s, '2026-10-01', '{}', 'Probe', "
            "'pending', now(), now(), 1)",
            (priya.employee_id,),
        )


def _hire_probe_employee(owner_url: str) -> None:
    # Someone without a private record yet, so creating one is not a duplicate.
    with psycopg.connect(libpq_url(owner_url)) as conn:
        conn.execute(
            "INSERT INTO app.employees (id, code, first_name, last_name, work_email, title, "
            "grade, department_id, location_id, employment_type, status, join_date, tile_color, "
            "created_at, updated_at, version) SELECT %s, 'EMP-9999', 'First', 'Probe', "
            "'first.probe@example.com', 'Analyst', 'L2', department_id, location_id, "
            "'full_time', 'active', '2026-10-26', '#000000', now(), now(), 1 "
            "FROM app.employees LIMIT 1",
            (PROBE_EMPLOYEE,),
        )


def expected_rows(owner_url: str, table: str, condition: str, principal: Principal | None) -> int:
    params = {
        "user": None if principal is None else principal.user_id,
        "employee": None if principal is None else principal.employee_id,
    }
    # The table and the condition are this module's constants.
    query = f"SELECT count(*) FROM {table} WHERE {condition}"  # noqa: S608
    with psycopg.connect(libpq_url(owner_url)) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def principal_of(context: RequestContext | None) -> Principal | None:
    return None if context is None else context.principal


@pytest.mark.parametrize("table", list(READS))
async def test_each_role_reads_exactly_the_rows_its_policy_allows(
    secured: Database, contexts: dict[str, RequestContext | None], table: str
) -> None:
    async with sessions_on(secured.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], table) for who in WHO}

    expected = {
        who: expected_rows(secured.owner_url, table, READS[table][who], principal_of(contexts[who]))
        for who in WHO
    }
    assert seen == expected


async def test_a_manager_reads_their_reports_private_records_but_never_their_pay(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[Persona, Principal],
) -> None:
    priya = {"priya": principals[Persona.PRIYA].employee_id}
    async with (
        sessions_on(secured.app_url) as sessions,
        transaction(sessions, contexts["arjun"]) as session,
    ):
        private = await session.scalar(
            text("SELECT count(*) FROM app.employee_private WHERE employee_id = :priya"), priya
        )
        pay = await session.scalar(
            text("SELECT count(*) FROM app.compensations WHERE employee_id = :priya"), priya
        )

    assert (private, pay) == (1, 0)


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_role_changes_exactly_the_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    async with sessions_on(secured.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def test_without_a_context_no_protected_row_is_visible(secured: Database) -> None:
    tables = [
        name
        for (name,) in fetch_all(
            secured.owner_url,
            "SELECT schemaname || '.' || tablename FROM pg_tables "
            "WHERE schemaname IN ('app', 'audit', 'ai') ORDER BY 1",
        )
    ]
    async with sessions_on(secured.app_url) as sessions:
        seen = {table: await visible_rows(sessions, None, table) for table in tables}

    assert len(tables) == len(READS)
    assert seen == dict.fromkeys(tables, 0)


async def test_a_context_never_outlives_its_transaction_on_a_pooled_connection(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    clock = FrozenClock(date(2026, 10, 26))
    engine = create_async_engine(sqlalchemy_url(secured.app_url), pool_size=1, max_overflow=0)
    sessions = make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, "test"))
    probe = text(
        "SELECT pg_backend_pid(), current_setting('app.role', true), "
        "(SELECT count(*) FROM app.users)"
    )
    try:
        async with transaction(sessions, contexts["kabir"]) as session:
            as_admin = (await session.execute(probe)).one()
        async with transaction(sessions, None) as session:
            as_nobody = (await session.execute(probe)).one()
        # A connection used without the application's session sets no context at all.
        async with engine.connect() as conn:
            raw = (await conn.execute(probe)).one()
    finally:
        await engine.dispose()

    users = expected_rows(secured.owner_url, "app.users", ALL, None)
    assert as_admin[0] == as_nobody[0] == raw[0]
    assert as_admin[1:] == ("admin", users)
    assert as_nobody[1:] == ("", 0)
    assert raw[1] in {"", None}
    assert raw[2] == 0


async def test_the_system_role_lasts_only_for_its_block(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    probe = text(
        "SELECT current_setting('app.role'), current_setting('app.user_id'), "
        "(SELECT count(*) FROM app.users)"
    )
    async with (
        sessions_on(secured.app_url) as sessions,
        transaction(sessions, contexts["priya"]) as session,
    ):
        before = (await session.execute(probe)).one()
        async with system_role(session):
            during = (await session.execute(probe)).one()
        after = (await session.execute(probe)).one()

    assert before[:2] == after[:2] == ("employee", before[1])
    assert during[0] == "system"
    # The user's id stays, so the audit log still names them.
    assert during[1] == before[1]
    assert (before[2], after[2]) == (1, 1)
    assert during[2] > 1


async def test_the_system_role_ends_even_when_its_block_raises(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    async with (
        sessions_on(secured.app_url) as sessions,
        transaction(sessions, contexts["priya"]) as session,
    ):
        with pytest.raises(LookupError):
            async with system_role(session):
                raise LookupError("handled by the caller")
        role = await session.scalar(text("SELECT current_setting('app.role')"))

    assert role == "employee"


async def test_a_savepoint_keeps_the_role_and_break_glass_its_transaction_has(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    probe = text("SELECT current_setting('app.role'), current_setting('app.break_glass')")
    async with (
        sessions_on(secured.app_url) as sessions,
        transaction(sessions, contexts["kabir"]) as session,
    ):
        await enable_break_glass(session)
        async with system_role(session):
            async with session.begin_nested():
                in_savepoint = (await session.execute(probe)).one()
            after_savepoint = (await session.execute(probe)).one()
        after_block = (await session.execute(probe)).one()

    # A savepoint is part of its transaction: it starts with the settings already in force.
    assert in_savepoint == after_savepoint == ("system", BREAK_GLASS_ON)
    assert after_block == ("admin", BREAK_GLASS_ON)


async def test_break_glass_shows_an_admin_everyones_pay_until_the_transaction_ends(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    pay = text("SELECT count(*) FROM app.compensations")
    total = expected_rows(secured.owner_url, "app.compensations", ALL, None)
    async with sessions_on(secured.app_url) as sessions:
        async with transaction(sessions, contexts["kabir"]) as session:
            own = await session.scalar(pay)
            await enable_break_glass(session)
            during = await session.scalar(pay)
        async with transaction(sessions, contexts["kabir"]) as session:
            next_transaction = await session.scalar(pay)
        async with transaction(sessions, contexts["priya"]) as session:
            await enable_break_glass(session)
            employee = await session.scalar(pay)

    assert own == next_transaction
    assert 0 < own < total
    assert during == total
    # Break-glass is for admins only.
    assert employee == expected_rows(
        secured.owner_url, "app.compensations", THEIR_RECORD, principal_of(contexts["priya"])
    )


async def test_the_subtree_check_is_an_index_lookup(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    async with (
        sessions_on(secured.app_url) as sessions,
        transaction(sessions, contexts["arjun"]) as session,
    ):
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        rows = await session.execute(text("EXPLAIN SELECT * FROM app.employee_private"))
        plan = "\n".join(line for (line,) in rows)

    # One lookup of the manager's subtree by ancestor, through an index of the closure table.
    assert "Seq Scan on reporting_closure" not in plan
    assert re.search(r"Index \w* ?Scan (using|on) (pk|ix)_reporting_closure", plan), plan
    assert re.search(r"Index Cond: \(+ancestor_id = ", plan), plan


# The reporting hierarchy: random moves keep the closure table exact and refuse every cycle.

PEOPLE: Final = 8
moves = st.lists(
    st.tuples(st.integers(0, PEOPLE - 1), st.none() | st.integers(0, PEOPLE - 1)),
    min_size=1,
    max_size=12,
)
first_managers = st.lists(st.none() | st.integers(0, PEOPLE - 1), min_size=PEOPLE, max_size=PEOPLE)


@pytest.fixture(scope="module")
def hierarchy_url(admin_url: str, roles: Roles, company_template: Database) -> Iterator[str]:
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy.app_url
    drop_database(admin_url, copy.name)


def closure_of(managers: dict[int, int | None]) -> set[tuple[int, int, int]]:
    """Every (ancestor, descendant, depth) of a forest given as person -> manager."""
    links = set()
    for person in managers:
        depth, above = 0, person
        while above is not None:
            links.add((above, person, depth))
            depth, above = depth + 1, managers[above]
    return links


def creates_cycle(managers: dict[int, int | None], person: int, manager: int | None) -> bool:
    above = manager
    while above is not None:
        if above == person:
            return True
        above = managers[above]
    return False


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(first=first_managers, changes=moves)
def test_manager_changes_keep_the_closure_exact_and_refuse_cycles(
    hierarchy_url: str, first: list[int | None], changes: list[tuple[int, int | None]]
) -> None:
    with psycopg.connect(libpq_url(hierarchy_url)) as conn:
        # The app role in a system context, so the trigger runs under the policies; the whole
        # example is rolled back.
        conn.execute("SELECT set_config('app.role', 'system', true)")
        department, location = conn.execute(
            "SELECT department_id, location_id FROM app.employees LIMIT 1"
        ).fetchone()
        people = [uuid.uuid4() for _ in range(PEOPLE)]
        index = {person: number for number, person in enumerate(people)}
        managers: dict[int, int | None] = {}
        for number, person in enumerate(people):
            # Only earlier people can be managers at first, so the start is a forest.
            manager = (
                first[number] if first[number] is not None and first[number] < number else None
            )
            managers[number] = manager
            conn.execute(
                "INSERT INTO app.employees (id, code, first_name, last_name, work_email, title, "
                "grade, department_id, location_id, manager_id, employment_type, status, "
                "join_date, tile_color, created_at, updated_at, version) VALUES (%s, %s, 'Probe', "
                "%s, %s, 'Analyst', 'L2', %s, %s, %s, 'full_time', 'active', '2026-10-26', "
                "'#000000', now(), now(), 1)",
                (
                    person,
                    f"EMP-{8000 + number}",
                    f"Number{number}",
                    f"probe.{number}@example.com",
                    department,
                    location,
                    None if manager is None else people[manager],
                ),
            )
        for person, manager in changes:
            cycle = person == manager or creates_cycle(managers, person, manager)
            try:
                with conn.transaction():
                    conn.execute(
                        "UPDATE app.employees SET manager_id = %s WHERE id = %s",
                        (None if manager is None else people[manager], people[person]),
                    )
            except CheckViolation:
                assert cycle
            else:
                assert not cycle
                managers[person] = manager
        rows = conn.execute(
            "SELECT ancestor_id, descendant_id, depth FROM app.reporting_closure "
            "WHERE descendant_id = ANY(%s)",
            (people,),
        ).fetchall()
        conn.rollback()

    assert {(index[up], index[down], depth) for up, down, depth in rows} == closure_of(managers)
