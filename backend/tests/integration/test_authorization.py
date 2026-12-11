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
    "get_meta",
    "health_live",
    "health_ready",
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
    "decide_approval": P.LEAVE_APPROVE,
    "decide_approvals": P.LEAVE_APPROVE,
    "list_notifications": None,
    "read_notification": None,
    "read_all_notifications": None,
    "get_notification_preferences": None,
    "update_notification_preferences": None,
    "stream_events": None,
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

    for operation in protected(company_app):
        needed = REQUIRED[operation.name]
        response = await call(api, operation, headers)
        if needed is not None and not has_permission(caller, needed):
            assert response.status_code == 403, operation.name
            assert response.json()["type"] == "urn:verve:problem:forbidden"
        else:
            assert response.status_code != 403, operation.name
        assert response.status_code < 500, (operation.name, response.text)
