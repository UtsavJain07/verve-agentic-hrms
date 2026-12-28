"""Every protected route refuses callers without a valid token, and roles without its permission."""

import random
import re
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, bearer
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.core.clock import FrozenClock
from verve.core.ids import IdFactory
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal, Role, encode_access_token
from verve.modules.identity.schemas import Persona

P = Permission
# Signing in and the health and build information work without a token.
PUBLIC = {
    "apply_for_job",
    "get_career_job",
    "get_meta",
    "health_live",
    "health_ready",
    "list_career_jobs",
    "list_personas",
    "login",
    "logout",
    "persona_login",
    "refresh_tokens",
}
# The permission each protected route needs; `None`: any signed-in user.
REQUIRED: dict[str, Permission | None] = {
    "get_me": None,
    "change_password": None,
    "update_my_private": None,
    "list_people": P.DIRECTORY_READ,
    "get_employee": P.DIRECTORY_READ,
    "get_employee_timeline": P.DIRECTORY_READ,
    "get_org_tree": P.DIRECTORY_READ,
    "list_departments": P.DIRECTORY_READ,
    "list_locations": P.DIRECTORY_READ,
    "get_dashboard_summary": P.DIRECTORY_READ,
    "get_employee_private": P.EMPLOYEE_PRIVATE_READ,
    "list_compensation": P.COMPENSATION_READ,
    "create_employee": P.EMPLOYEE_WRITE,
    "update_employee": P.EMPLOYEE_WRITE,
    "transfer_employee": P.EMPLOYEE_WRITE,
    "exit_employee": P.EMPLOYEE_WRITE,
    "create_department": P.EMPLOYEE_WRITE,
    "update_department": P.EMPLOYEE_WRITE,
    "create_location": P.EMPLOYEE_WRITE,
    "list_audit_events": P.AUDIT_READ,
    "verify_audit_chain": P.AUDIT_READ,
    "list_admin_users": P.ADMIN_USERS,
    "update_admin_user": P.ADMIN_USERS,
    "revoke_user_sessions": P.ADMIN_USERS,
    "list_admin_emails": P.ADMIN_EMAILS,
    "list_admin_jobs": P.ADMIN_JOBS,
    "retry_admin_job": P.ADMIN_JOBS,
    "clock_attendance": P.ATTENDANCE_MARK,
    "get_attendance": P.ATTENDANCE_MARK,
    "get_team_attendance": P.ATTENDANCE_MARK,
    "create_regularisation": P.ATTENDANCE_MARK,
    "list_regularisations": P.ATTENDANCE_MARK,
    "cancel_regularisation": P.ATTENDANCE_MARK,
    "list_holidays": P.DIRECTORY_READ,
    "list_leave_types": P.DIRECTORY_READ,
    "create_leave_type": P.LEAVE_MANAGE,
    "update_leave_type": P.LEAVE_MANAGE,
    "get_leave_balances": P.LEAVE_APPLY,
    "list_leave_ledger": P.LEAVE_APPLY,
    "preview_leave_request": P.LEAVE_APPLY,
    "create_leave_request": P.LEAVE_APPLY,
    "list_leave_requests": P.LEAVE_APPLY,
    "get_leave_request": P.LEAVE_APPLY,
    "cancel_leave_request": P.LEAVE_APPLY,
    "withdraw_leave_request": P.LEAVE_APPLY,
    "adjust_leave_balance": P.LEAVE_MANAGE,
    "get_leave_calendar": P.DIRECTORY_READ,
    "list_availability": P.DIRECTORY_READ,
    "list_approvals": None,
    "get_approval": None,
    "decide_approval": None,
    "decide_approvals": None,
    "list_notifications": None,
    "read_notification": None,
    "read_all_notifications": None,
    "get_notification_preferences": None,
    "update_notification_preferences": None,
    "stream_events": None,
    "list_salary_structures": P.PAYROLL_RUN,
    "create_salary_structure": P.PAYROLL_RUN,
    "update_salary_structure": P.PAYROLL_RUN,
    "create_compensation": P.COMPENSATION_WRITE,
    "list_payroll_runs": P.PAYROLL_RUN,
    "create_payroll_run": P.PAYROLL_RUN,
    "get_payroll_run": P.PAYROLL_RUN,
    "compute_payroll_run": P.PAYROLL_RUN,
    "submit_payroll_run": P.PAYROLL_RUN,
    "reopen_payroll_run": P.PAYROLL_RUN,
    "finalize_payroll_run": P.PAYROLL_FINALIZE,
    "mark_payroll_run_paid": P.PAYROLL_FINALIZE,
    "get_payroll_run_summary": P.PAYROLL_RUN,
    "list_run_payslips": P.PAYROLL_RUN,
    "list_payroll_anomalies": P.PAYROLL_RUN,
    "accept_payroll_anomaly": P.PAYROLL_RUN,
    "accept_payroll_anomalies": P.PAYROLL_RUN,
    "get_payroll_rules": P.PAYROLL_RUN,
    "list_payslips": P.COMPENSATION_READ,
    "get_payslip": P.COMPENSATION_READ,
    "request_bank_change": None,
    "list_my_bank_changes": None,
    "cancel_bank_change": None,
    "list_grades": P.DIRECTORY_READ,
    "list_review_cycles": None,
    "create_review_cycle": P.PERFORMANCE_MANAGE,
    "update_review_cycle": P.PERFORMANCE_MANAGE,
    "activate_review_cycle": P.PERFORMANCE_MANAGE,
    "close_review_cycle": P.PERFORMANCE_MANAGE,
    "list_goals": None,
    "create_goal": None,
    "get_goal": None,
    "update_goal": None,
    "create_key_result": None,
    "update_key_result": None,
    "list_reviews": None,
    "get_review": None,
    "submit_self_review": None,
    "submit_manager_review": None,
    "get_ninebox": P.PERFORMANCE_CALIBRATE,
    "place_on_ninebox": P.PERFORMANCE_CALIBRATE,
    "list_announcements": None,
    "create_announcement": P.ANNOUNCEMENTS_MANAGE,
    "get_announcement": None,
    "update_announcement": P.ANNOUNCEMENTS_MANAGE,
    "delete_announcement": P.ANNOUNCEMENTS_MANAGE,
    "publish_announcement": P.ANNOUNCEMENTS_MANAGE,
    "archive_announcement": P.ANNOUNCEMENTS_MANAGE,
    "add_reaction": None,
    "remove_reaction": None,
    "list_requisitions": P.RECRUITING_READ,
    "get_requisition": P.RECRUITING_READ,
    "get_pipeline": P.RECRUITING_READ,
    "create_requisition": P.RECRUITING_WRITE,
    "update_requisition": P.RECRUITING_WRITE,
    "delete_requisition": P.RECRUITING_WRITE,
    "submit_requisition": P.RECRUITING_WRITE,
    "withdraw_requisition": P.RECRUITING_WRITE,
    "hold_requisition": P.RECRUITING_WRITE,
    "reopen_requisition": P.RECRUITING_WRITE,
    "close_requisition": P.RECRUITING_WRITE,
    "move_application": P.RECRUITING_WRITE,
    "schedule_interview": P.RECRUITING_WRITE,
    "reschedule_interview": P.RECRUITING_WRITE,
    "cancel_interview": P.RECRUITING_WRITE,
    "add_application": P.RECRUITING_MANAGE,
    "update_candidate": P.RECRUITING_MANAGE,
    "upload_resume": P.RECRUITING_MANAGE,
    "get_resume": None,
    "download_resume": None,
    "get_application": None,
    "get_application_timeline": None,
    "list_application_interviews": None,
    "list_interviews": None,
    "get_interview": None,
    "submit_scorecard": None,
    "list_scorecards": None,
    "list_offer_templates": P.COMPENSATION_WRITE,
    "list_offers": P.COMPENSATION_WRITE,
    "create_offer": P.COMPENSATION_WRITE,
    "get_offer": P.COMPENSATION_WRITE,
    "update_offer": P.COMPENSATION_WRITE,
    "send_offer": P.COMPENSATION_WRITE,
    "accept_offer": P.COMPENSATION_WRITE,
    "decline_offer": P.COMPENSATION_WRITE,
    "withdraw_offer": P.COMPENSATION_WRITE,
    "list_checklists": None,
    "get_checklist": None,
    "list_my_tasks": None,
    "complete_task": None,
    "reopen_task": None,
    "skip_task": None,
    "list_checklist_templates": P.EMPLOYEE_WRITE,
    "create_checklist_template": P.EMPLOYEE_WRITE,
    "update_checklist_template": P.EMPLOYEE_WRITE,
    "add_template_task": P.EMPLOYEE_WRITE,
    "update_template_task": P.EMPLOYEE_WRITE,
    "remove_template_task": P.EMPLOYEE_WRITE,
    "preview_hire": P.COMPENSATION_WRITE,
    "hire_candidate": P.COMPENSATION_WRITE,
    "ask_policies": None,
    "search_policies": P.KNOWLEDGE_MANAGE,
    "get_answer": None,
    "give_answer_feedback": None,
    "get_ai_usage": P.AI_QUALITY_READ,
    "list_documents": None,
    "create_document": P.KNOWLEDGE_MANAGE,
    "get_document": None,
    "update_document": P.KNOWLEDGE_MANAGE,
    "archive_document": P.KNOWLEDGE_MANAGE,
    "upload_document_version": P.KNOWLEDGE_MANAGE,
    "get_document_version": None,
    "get_version_content": None,
    "list_version_chunks": None,
    "download_version_file": None,
    "publish_document_version": P.KNOWLEDGE_MANAGE,
    "discard_document_version": P.KNOWLEDGE_MANAGE,
    # The assistant: every signed-in person; its tools carry the permissions.
    "start_thread": None,
    "list_threads": None,
    "get_thread": None,
    "delete_thread": None,
    "start_run": None,
    "list_runs": None,
    "get_run": None,
    "stream_run_events": None,
    "decide_run_actions": None,
    "cancel_run": None,
    "resume_run": None,
    "replay_run": None,
    "give_run_feedback": None,
    "list_suggestions": None,
    # Rubrics and AI screening: hiring managers read their own jobs', HR and admins run them.
    "get_rubric": P.RECRUITING_READ,
    "list_screenings": P.RECRUITING_READ,
    "get_screening_batch": P.RECRUITING_READ,
    "get_screening": P.RECRUITING_READ,
    "get_application_screening": P.RECRUITING_READ,
    "draft_rubric": P.RECRUITING_MANAGE,
    "create_rubric": P.RECRUITING_MANAGE,
    "update_rubric": P.RECRUITING_MANAGE,
    "submit_rubric": P.RECRUITING_MANAGE,
    "update_screening_settings": P.RECRUITING_MANAGE,
    "start_screening": P.RECRUITING_MANAGE,
    "start_fairness_audit": P.RECRUITING_MANAGE,
    "list_fairness_audits": P.RECRUITING_MANAGE,
    "get_fairness_audit": P.RECRUITING_MANAGE,
    # Ask your data: managers, HR and admins.
    "get_analytics_catalogue": P.ANALYTICS_QUERY,
    "get_analytics_dashboards": P.ANALYTICS_QUERY,
    "ask_analytics_question": P.ANALYTICS_QUERY,
    "list_analytics_questions": P.ANALYTICS_QUERY,
    "list_analytics_pins": P.ANALYTICS_QUERY,
    "create_analytics_pin": P.ANALYTICS_QUERY,
    "delete_analytics_pin": P.ANALYTICS_QUERY,
    # Personal access tokens and the MCP connection: every role, each person for their own.
    "list_access_tokens": P.MCP_TOKEN_MANAGE,
    "create_access_token": P.MCP_TOKEN_MANAGE,
    "revoke_access_token": P.MCP_TOKEN_MANAGE,
    "get_mcp_connection": P.MCP_TOKEN_MANAGE,
    "list_mcp_activity": P.MCP_TOKEN_MANAGE,
    # Guardrail events: HR and admins.
    "list_guardrail_events": P.AI_QUALITY_READ,
    # The quality pages and the AI usage history: HR and admins.
    "get_quality_overview": P.AI_QUALITY_READ,
    "list_eval_runs": P.AI_QUALITY_READ,
    "get_eval_run": P.AI_QUALITY_READ,
    "list_eval_results": P.AI_QUALITY_READ,
    "get_redteam_matrix": P.AI_QUALITY_READ,
    "get_fairness_view": P.AI_QUALITY_READ,
    "get_guardrail_summary": P.AI_QUALITY_READ,
    "get_judge_agreement": P.AI_QUALITY_READ,
    "get_ai_usage_history": P.AI_QUALITY_READ,
}
# A stream that ends almost at once, so a test that opens one does not wait ten minutes.
SHORT_STREAM: Final = timedelta(milliseconds=50)
PATH_PARAMETER = re.compile(r"\{[^}]+\}")
# The seeded persona who has each role.
PERSONA_OF: dict[Role, Persona] = {
    Role.EMPLOYEE: Persona.PRIYA,
    Role.MANAGER: Persona.ARJUN,
    Role.HR: Persona.MEERA,
    Role.ADMIN: Persona.KABIR,
}


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    name: str


def operations(app: FastAPI) -> list[Operation]:
    """Every operation of the app, from its OpenAPI schema (operation ids are route names)."""
    return [
        Operation(method.upper(), path, operation["operationId"])
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
    ]


def protected(app: FastAPI) -> list[Operation]:
    return [operation for operation in operations(app) if operation.name not in PUBLIC]


async def call(
    client: httpx.AsyncClient, operation: Operation, headers: dict[str, str]
) -> httpx.Response:
    """Call an operation with made-up ids and no body: enough to reach its access checks."""
    path = PATH_PARAMETER.sub(lambda _: str(uuid.uuid4()), operation.path)
    return await client.request(operation.method, path, headers=headers)


def principal(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def test_every_route_is_public_or_has_a_known_permission(app: FastAPI) -> None:
    names = [operation.name for operation in operations(app)]

    assert len(names) == len(set(names))
    assert set(names) == PUBLIC | set(REQUIRED)


async def test_protected_routes_need_a_token(app: FastAPI, run_app: AppRunner) -> None:
    async with run_app(app) as client:
        for operation in protected(app):
            response = await call(client, operation, {})
            assert response.status_code == 401, operation.name
            assert response.headers["www-authenticate"] == "Bearer"
            assert response.json()["type"] == "urn:verve:problem:unauthorized"


@pytest.mark.parametrize("token", ["garbage", "a.b.c", "Bearer", ""])
async def test_protected_routes_refuse_malformed_tokens(
    app: FastAPI, run_app: AppRunner, token: str
) -> None:
    async with run_app(app) as client:
        for operation in protected(app):
            response = await call(client, operation, {"Authorization": f"Bearer {token}"})
            assert response.status_code == 401, operation.name


async def test_protected_routes_refuse_expired_and_foreign_tokens(
    app: FastAPI, run_app: AppRunner, anchor: date
) -> None:
    yesterday = FrozenClock(anchor - timedelta(days=1))
    ids = IdFactory(yesterday, random.Random(1), "test")
    secret = app.state.jwt_secret.get_secret_value()
    expired, _ = encode_access_token(principal(Role.ADMIN), clock=yesterday, ids=ids, secret=secret)
    foreign, _ = encode_access_token(
        principal(Role.ADMIN), clock=app.state.clock, ids=ids, secret=secret[::-1]
    )

    async with run_app(app) as client:
        for operation in protected(app):
            for token in (expired, foreign):
                response = await call(client, operation, {"Authorization": f"Bearer {token}"})
                assert response.status_code == 401, operation.name
                assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'


@pytest.mark.parametrize("role", list(Role))
async def test_each_role_reaches_exactly_the_routes_its_permissions_open(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database, role: Role
) -> None:
    # A real user of each role: the admin routes read the acting admin's own row again, and
    # refuse a token whose user is not an active admin.
    caller = persona_principals(company.owner_url)[PERSONA_OF[role]]
    assert caller.role is role
    headers = bearer(company_app, caller)
    company_app.state.stream_lifetime = SHORT_STREAM

    # Every wrong answer is listed, not just the first, so one failure cannot hide another.
    wrong: list[tuple[str, int]] = []
    for operation in protected(company_app):
        needed = REQUIRED[operation.name]
        must_refuse = needed is not None and not has_permission(caller, needed)
        response = await call(api, operation, headers)
        refused = response.status_code == 403 and (
            not must_refuse or response.json()["type"] == "urn:verve:problem:forbidden"
        )
        if refused != must_refuse or response.status_code >= 500:
            wrong.append((operation.name, response.status_code))
    assert wrong == []
