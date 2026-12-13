"""The role -> permission matrix, and the `require` dependency that enforces it."""

import uuid
from typing import Annotated

import pytest
from fastapi import FastAPI

from testkit import AppRunner, bearer
from verve.core.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    has_permission,
    permissions_for,
    require,
)
from verve.core.security import Principal, Role

P = Permission
EVERYONE = {
    P.DIRECTORY_READ,
    P.EMPLOYEE_PRIVATE_READ,
    P.COMPENSATION_READ,
    P.ATTENDANCE_MARK,
    P.LEAVE_APPLY,
    P.MCP_TOKEN_MANAGE,
}
MANAGER = EVERYONE | {
    P.LEAVE_APPROVE,
    P.RECRUITING_READ,
    P.RECRUITING_WRITE,
    P.ANALYTICS_QUERY,
    P.PERFORMANCE_CALIBRATE,
}
PEOPLE_ADMIN = MANAGER | {
    P.EMPLOYEE_WRITE,
    P.KNOWLEDGE_MANAGE,
    P.AUDIT_READ,
    P.AI_QUALITY_READ,
    P.ANNOUNCEMENTS_MANAGE,
    P.RECRUITING_MANAGE,
}
EXPECTED = {
    Role.EMPLOYEE: EVERYONE,
    Role.MANAGER: MANAGER,
    Role.HR: PEOPLE_ADMIN
    | {
        P.LEAVE_MANAGE,
        P.COMPENSATION_WRITE,
        P.PAYROLL_RUN,
        P.PAYROLL_FINALIZE,
        P.PERFORMANCE_MANAGE,
    },
    Role.ADMIN: PEOPLE_ADMIN | {P.ADMIN_USERS, P.ADMIN_SETTINGS, P.ADMIN_JOBS, P.ADMIN_EMAILS},
}


def principal(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


@pytest.mark.parametrize("role", list(Role))
def test_each_role_has_exactly_its_permissions(role: Role) -> None:
    assert permissions_for(role) == EXPECTED[role]
    assert all(has_permission(principal(role), p) is (p in EXPECTED[role]) for p in Permission)


def test_every_role_is_in_the_matrix() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_roles_build_on_each_other() -> None:
    assert permissions_for(Role.EMPLOYEE) < permissions_for(Role.MANAGER)
    assert permissions_for(Role.MANAGER) < permissions_for(Role.HR)
    assert permissions_for(Role.MANAGER) < permissions_for(Role.ADMIN)


def test_payroll_and_user_administration_are_kept_apart() -> None:
    hr, admin = permissions_for(Role.HR), permissions_for(Role.ADMIN)

    assert {P.PAYROLL_RUN, P.PAYROLL_FINALIZE, P.COMPENSATION_WRITE} <= hr - admin
    assert {P.ADMIN_USERS, P.ADMIN_SETTINGS} <= admin - hr


def test_review_cycles_are_hrs_and_calibration_starts_with_managers() -> None:
    hr, admin = permissions_for(Role.HR), permissions_for(Role.ADMIN)

    assert P.PERFORMANCE_MANAGE in hr - admin
    assert P.PERFORMANCE_CALIBRATE in permissions_for(Role.MANAGER) & hr & admin
    assert P.PERFORMANCE_CALIBRATE not in permissions_for(Role.EMPLOYEE)


def test_announcements_are_managed_by_hr_and_admins_only() -> None:
    managing = {role for role in Role if P.ANNOUNCEMENTS_MANAGE in permissions_for(role)}

    assert managing == {Role.HR, Role.ADMIN}


def test_managers_work_on_their_own_jobs_and_hr_and_admins_manage_recruiting() -> None:
    managing = {role for role in Role if P.RECRUITING_MANAGE in permissions_for(role)}
    working = {role for role in Role if P.RECRUITING_WRITE in permissions_for(role)}

    assert managing == {Role.HR, Role.ADMIN}
    assert working == {Role.MANAGER, Role.HR, Role.ADMIN}


def test_leave_policy_is_hrs_and_the_background_jobs_are_admins() -> None:
    hr, admin = permissions_for(Role.HR), permissions_for(Role.ADMIN)

    assert P.LEAVE_MANAGE in hr - admin
    assert {P.ADMIN_JOBS, P.ADMIN_EMAILS} <= admin - hr


def test_the_matrix_cannot_be_changed_at_runtime() -> None:
    with pytest.raises(TypeError):
        ROLE_PERMISSIONS[Role.EMPLOYEE] = frozenset(Permission)  # type: ignore[index]


@pytest.fixture
def guarded(app: FastAPI) -> FastAPI:
    @app.get("/audit-probe")
    async def audit_probe(
        caller: Annotated[Principal, require(P.AUDIT_READ, P.DIRECTORY_READ)],
    ) -> dict[str, str]:
        return {"role": caller.role.value}

    return app


@pytest.mark.parametrize("role", [Role.HR, Role.ADMIN])
async def test_require_admits_roles_holding_every_permission(
    guarded: FastAPI, run_app: AppRunner, role: Role
) -> None:
    async with run_app(guarded) as client:
        response = await client.get("/audit-probe", headers=bearer(guarded, principal(role)))

    assert response.status_code == 200
    assert response.json() == {"role": role.value}


@pytest.mark.parametrize("role", [Role.EMPLOYEE, Role.MANAGER])
async def test_require_refuses_other_roles_with_a_forbidden_problem(
    guarded: FastAPI, run_app: AppRunner, role: Role
) -> None:
    async with run_app(guarded) as client:
        response = await client.get("/audit-probe", headers=bearer(guarded, principal(role)))

    assert response.status_code == 403
    problem = response.json()
    assert problem["type"] == "urn:verve:problem:forbidden"
    assert problem["detail"] == "Your role does not grant audit.read."


async def test_require_needs_a_signed_in_caller(guarded: FastAPI, run_app: AppRunner) -> None:
    async with run_app(guarded) as client:
        response = await client.get("/audit-probe")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
