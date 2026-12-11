"""Seeded people other than the personas, found by what a test needs of them."""

import uuid
from typing import Any, LiteralString

import psycopg

from testkit.databases import fetch_all
from verve.core.security import Principal, Role


def principal_for(owner_url: str, employee_id: uuid.UUID) -> Principal:
    """Return the principal of an employee's user, read as the schema owner."""
    ((user_id, role),) = fetch_all(
        owner_url, "SELECT id, role FROM app.users WHERE employee_id = %s", (employee_id,)
    )
    return Principal(user_id, employee_id, Role(role))


def someone(owner_url: str, condition: LiteralString, params: tuple[Any, ...] = ()) -> Principal:
    """Return the first current employee, by code, for whom `condition` holds.

    Args:
        owner_url: The schema owner's URL of the company database.
        condition: A condition on `e` (the employee) and `u` (their user).
        params: The condition's parameters.

    Returns:
        Their principal.
    """
    # The condition is the calling test's constant, never input.
    query: LiteralString = (
        "SELECT e.id FROM app.employees e JOIN app.users u ON u.employee_id = e.id "  # noqa: S608
        "WHERE u.is_active AND e.status <> 'exited' AND (" + condition + ") "
        "ORDER BY e.code LIMIT 1"
    )
    ((employee_id,),) = fetch_all(owner_url, query, params)
    return principal_for(owner_url, employee_id)


def leave_type_id(owner_url: str, code: str) -> uuid.UUID:
    """Return the id of a leave type by its code."""
    ((type_id,),) = fetch_all(owner_url, "SELECT id FROM app.leave_types WHERE code = %s", (code,))
    found: uuid.UUID = type_id
    return found


def act_as(conn: psycopg.Connection[Any], principal: Principal) -> None:
    """Act for someone in the connection's current transaction, as each of their requests does."""
    conn.execute(
        "SELECT set_config('app.user_id', %s, true), set_config('app.employee_id', %s, true), "
        "set_config('app.role', %s, true)",
        (str(principal.user_id), str(principal.employee_id), principal.role.value),
    )
