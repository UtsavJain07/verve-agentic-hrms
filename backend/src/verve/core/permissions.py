"""The permission matrix: which role may use which feature, checked on every route.

Routes declare the permission they need with `require(...)`; a caller without it gets a 403
problem. A permission says what kind of thing a role may do, not on which rows: whether that is
the caller's own record, their reporting subtree or everyone is decided by the service and,
underneath it, by row-level security in Postgres.

The matrix lists features that arrive in later versions too, so every role's set is complete.
"""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final

from fastapi import Depends

from verve.core.context import CurrentPrincipal
from verve.core.errors import Forbidden
from verve.core.security import Principal, Role


class Permission(StrEnum):
    """A feature a role may use."""

    DIRECTORY_READ = "directory.read"
    EMPLOYEE_PRIVATE_READ = "employee.private.read"
    EMPLOYEE_WRITE = "employee.write"
    COMPENSATION_READ = "compensation.read"
    COMPENSATION_WRITE = "compensation.write"
    ATTENDANCE_MARK = "attendance.mark"
    LEAVE_APPLY = "leave.apply"
    LEAVE_APPROVE = "leave.approve"
    LEAVE_MANAGE = "leave.manage"
    PAYROLL_RUN = "payroll.run"
    PAYROLL_FINALIZE = "payroll.finalize"
    PERFORMANCE_MANAGE = "performance.manage"
    PERFORMANCE_CALIBRATE = "performance.calibrate"
    ANNOUNCEMENTS_MANAGE = "announcements.manage"
    RECRUITING_READ = "recruiting.read"
    RECRUITING_WRITE = "recruiting.write"
    RECRUITING_MANAGE = "recruiting.manage"
    KNOWLEDGE_MANAGE = "knowledge.manage"
    ANALYTICS_QUERY = "analytics.query"
    AUDIT_READ = "audit.read"
    ADMIN_USERS = "admin.users"
    ADMIN_SETTINGS = "admin.settings"
    ADMIN_JOBS = "admin.jobs"
    ADMIN_EMAILS = "admin.emails"
    AI_QUALITY_READ = "ai.quality.read"
    MCP_TOKEN_MANAGE = "mcp.token.manage"  # noqa: S105 - a permission name, not a secret


# Everyone: the public directory, their own records, their own leave and attendance, and their
# own personal access tokens for MCP clients.
_EVERYONE: Final = frozenset(
    {
        Permission.DIRECTORY_READ,
        Permission.EMPLOYEE_PRIVATE_READ,
        Permission.COMPENSATION_READ,
        Permission.ATTENDANCE_MARK,
        Permission.LEAVE_APPLY,
        Permission.MCP_TOKEN_MANAGE,
    }
)
# Managers also act for their reporting subtree and their own job requisitions, and calibrate
# their subtree on the 9-box.
_MANAGER: Final = _EVERYONE | {
    Permission.LEAVE_APPROVE,
    Permission.RECRUITING_READ,
    Permission.RECRUITING_WRITE,
    Permission.ANALYTICS_QUERY,
    Permission.PERFORMANCE_CALIBRATE,
}
# HR and admins share the people-management features, company announcements included, and in
# recruiting they add candidates, keep their details and resumes, and work on every requisition.
_PEOPLE_ADMIN: Final = _MANAGER | {
    Permission.EMPLOYEE_WRITE,
    Permission.KNOWLEDGE_MANAGE,
    Permission.AUDIT_READ,
    Permission.AI_QUALITY_READ,
    Permission.ANNOUNCEMENTS_MANAGE,
    Permission.RECRUITING_MANAGE,
}

ROLE_PERMISSIONS: Final[Mapping[Role, frozenset[Permission]]] = MappingProxyType(
    {
        Role.EMPLOYEE: _EVERYONE,
        Role.MANAGER: _MANAGER,
        # Pay, leave policy and review cycles are HR's: leave types and balance adjustments, pay
        # revisions, review cycles, and payroll, whose preparer and finalizer must be different
        # HR users.
        Role.HR: _PEOPLE_ADMIN
        | {
            Permission.LEAVE_MANAGE,
            Permission.COMPENSATION_WRITE,
            Permission.PAYROLL_RUN,
            Permission.PAYROLL_FINALIZE,
            Permission.PERFORMANCE_MANAGE,
        },
        # Separation of duties: admins manage users, settings and the background jobs but never
        # run payroll or change pay, and read other people's pay only through an audited
        # break-glass read.
        Role.ADMIN: _PEOPLE_ADMIN
        | {
            Permission.ADMIN_USERS,
            Permission.ADMIN_SETTINGS,
            Permission.ADMIN_JOBS,
            Permission.ADMIN_EMAILS,
        },
    }
)


def permissions_for(role: Role) -> frozenset[Permission]:
    """Return the permissions of `role`."""
    return ROLE_PERMISSIONS[role]


def has_permission(principal: Principal, permission: Permission) -> bool:
    """Return whether `principal`'s role grants `permission`."""
    return permission in ROLE_PERMISSIONS[principal.role]


def require(*permissions: Permission) -> Any:
    """Return a dependency that admits only callers holding every one of `permissions`.

    Use it as a parameter, `principal: Annotated[Principal, require(Permission.AUDIT_READ)]`,
    or in a route's `dependencies`. A caller without a valid token gets a 401 problem; a caller
    whose role lacks a permission gets a 403 problem.

    Args:
        permissions: The permissions the route needs.

    Returns:
        A `Depends` marker that resolves to the caller's `Principal`.
    """

    async def check(principal: CurrentPrincipal) -> Principal:
        missing = [p.value for p in permissions if not has_permission(principal, p)]
        if missing:
            raise Forbidden(f"Your role does not grant {', '.join(missing)}.")
        return principal

    return Depends(check)
