"""Routes of people, the org chart, departments and offices.

Every route needs a signed-in user. Reads need `directory.read` (everyone); changes need
`employee.write` (HR and admins), except people's own private details and pay revisions, which
need `compensation.write` (HR only). Creates accept an `Idempotency-Key`; updates need
`If-Match` with the `ETag` that was read.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from verve.core.clock import ClockDep
from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.audit.schemas import AuditEvent
from verve.modules.org import private, service, structure
from verve.modules.org.models import EmployeeStatus
from verve.modules.org.schemas import (
    BreakGlassReason,
    Compensation,
    CompensationCreate,
    Department,
    DepartmentCreate,
    DepartmentUpdate,
    Employee,
    EmployeeCard,
    EmployeeCreate,
    EmployeePrivate,
    EmployeeUpdate,
    ExitRequest,
    Location,
    LocationCreate,
    OrgNode,
    PeopleSort,
    PrivateSelfUpdate,
    Transfer,
)
from verve.modules.org.service import PeopleFilters

router = APIRouter(tags=["people"])
org_router = APIRouter(tags=["org"])

Reader = Annotated[Principal, require(Permission.DIRECTORY_READ)]
Writer = Annotated[Principal, require(Permission.EMPLOYEE_WRITE)]


@router.get("/people", name="list_people")
async def list_people(
    _reader: Reader,
    session: SessionDep,
    q: Annotated[
        str | None, Query(max_length=100, description="Name, code, email, title or skill.")
    ] = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    status: Annotated[
        EmployeeStatus | None, Query(description="Without it, people who have left are hidden.")
    ] = None,
    manager_id: Annotated[uuid.UUID | None, Query(description="Only their direct reports.")] = None,
    sort: PeopleSort = PeopleSort.NAME,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[EmployeeCard]:
    """Search and filter the directory."""
    filters = PeopleFilters(
        q=q,
        department_id=department_id,
        location_id=location_id,
        status=status,
        manager_id=manager_id,
    )
    items, next_cursor = await service.list_people(
        session, filters, sort=sort, cursor=cursor, limit=limit
    )
    return Page[EmployeeCard](items=items, next_cursor=next_cursor)


@router.post(
    "/people",
    name="create_employee",
    status_code=HTTPStatus.CREATED,
    response_model=Employee,
)
async def create_employee(
    body: EmployeeCreate,
    writer: Writer,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> Employee | JSONResponse:
    """Hire someone: their record, job history and (by default) a user without a password."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    employee = await service.create_employee(session, writer, body)
    await idempotency.save(session, HTTPStatus.CREATED, employee)
    set_etag(response, employee.version)
    return employee


@router.get("/people/{employee_id}", name="get_employee")
async def get_employee(
    employee_id: uuid.UUID, _reader: Reader, session: SessionDep, response: Response
) -> Employee:
    """Return a person's public record, with its `ETag`."""
    employee = await service.get_employee(session, employee_id)
    set_etag(response, employee.version)
    return employee


@router.patch("/people/{employee_id}", name="update_employee")
async def update_employee(
    employee_id: uuid.UUID,
    body: EmployeeUpdate,
    _writer: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Employee:
    """Correct a person's public record; needs `If-Match`.

    A new work email is also the person's new sign-in email.
    """
    employee = await service.update_employee(session, employee_id, body, if_match)
    set_etag(response, employee.version)
    return employee


@router.get("/people/{employee_id}/private", name="get_employee_private")
async def get_employee_private(
    employee_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.EMPLOYEE_PRIVATE_READ)],
    session: SessionDep,
    response: Response,
) -> EmployeePrivate:
    """Return a private record: for the person, their managers up the line, HR and admins."""
    record = await private.get_private(session, principal, employee_id)
    set_etag(response, record.version)
    return record


@router.patch("/me/private", name="update_my_private")
async def update_my_private(
    body: PrivateSelfUpdate,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> EmployeePrivate:
    """Change your own phone, address or emergency contact; needs `If-Match`."""
    record = await private.update_own_private(session, principal, body, if_match)
    set_etag(response, record.version)
    return record


@router.get("/people/{employee_id}/compensation", name="list_compensation")
async def list_compensation(
    employee_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.COMPENSATION_READ)],
    session: SessionDep,
    break_glass_reason: Annotated[
        BreakGlassReason | None,
        Query(description="Admins only: why you need this person's pay. The read is audited."),
    ] = None,
) -> list[Compensation]:
    """Return a person's pay history: for the person and HR, or an admin's break-glass read."""
    return await private.list_compensation(session, principal, employee_id, break_glass_reason)


@router.post(
    "/people/{employee_id}/compensation",
    name="create_compensation",
    status_code=HTTPStatus.CREATED,
    response_model=Compensation,
)
async def create_compensation(
    employee_id: uuid.UUID,
    body: CompensationCreate,
    _writer: Annotated[Principal, require(Permission.COMPENSATION_WRITE)],
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Compensation | JSONResponse:
    """Record a pay revision (HR) from a date; the history keeps every earlier one.

    It starts on or after the join date and not before the first day of the previous month;
    without a structure, the default one splits it when payroll is computed.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    compensation = await private.create_compensation(session, employee_id, body)
    await idempotency.save(session, HTTPStatus.CREATED, compensation)
    return compensation


@router.post("/people/{employee_id}/transfer", name="transfer_employee", response_model=Employee)
async def transfer_employee(
    employee_id: uuid.UUID,
    body: Transfer,
    _writer: Writer,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> Employee | JSONResponse:
    """Move someone to a new department, manager, office, title or grade from a date."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    employee = await service.transfer_employee(session, employee_id, body)
    await idempotency.save(session, HTTPStatus.OK, employee)
    set_etag(response, employee.version)
    return employee


@router.post("/people/{employee_id}/exit", name="exit_employee")
async def exit_employee(
    employee_id: uuid.UUID,
    body: ExitRequest,
    _writer: Writer,
    session: SessionDep,
    response: Response,
) -> Employee:
    """Record a last working day; refused while people still report to the person (409).

    An exit dated before today deactivates the person's user and ends their sessions, so it is
    refused for the last active admin (409 `last-admin`).
    """
    # A leaver works the whole last working day, so an exit dated today or later stays on notice
    # and the nightly exits job completes it after that day.
    employee = await service.exit_employee(session, employee_id, body)
    set_etag(response, employee.version)
    return employee


@router.get("/people/{employee_id}/timeline", name="get_employee_timeline")
async def get_employee_timeline(
    employee_id: uuid.UUID,
    principal: Reader,
    session: SessionDep,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[AuditEvent]:
    """Return the audited changes about a person, newest first: for HR, admins and the person."""
    items, next_cursor = await private.timeline(
        session, principal, employee_id, cursor=cursor, limit=limit
    )
    return Page[AuditEvent](items=items, next_cursor=next_cursor)


@org_router.get("/org/tree", name="get_org_tree")
async def get_org_tree(
    _reader: Reader,
    session: SessionDep,
    root: Annotated[
        uuid.UUID | None, Query(description="The person at the top; default: top of the org.")
    ] = None,
    depth: Annotated[int, Query(ge=1, le=structure.MAX_TREE_DEPTH)] = structure.DEFAULT_TREE_DEPTH,
) -> OrgNode:
    """Return the org chart below a person, `depth` levels down (1-6)."""
    return await structure.org_tree(session, root, depth)


@org_router.get("/departments", name="list_departments")
async def list_departments(
    _reader: Reader, session: SessionDep, clock: ClockDep
) -> list[Department]:
    """List departments with their heads and headcounts."""
    return await structure.list_departments(session, clock.today())


@org_router.post(
    "/departments",
    name="create_department",
    status_code=HTTPStatus.CREATED,
    response_model=Department,
)
async def create_department(
    body: DepartmentCreate,
    _writer: Writer,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
    clock: ClockDep,
) -> Department | JSONResponse:
    """Create a department."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    department = await structure.create_department(session, body, clock.today())
    await idempotency.save(session, HTTPStatus.CREATED, department)
    set_etag(response, department.version)
    return department


@org_router.patch("/departments/{department_id}", name="update_department")
async def update_department(
    department_id: uuid.UUID,
    body: DepartmentUpdate,
    _writer: Writer,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
    clock: ClockDep,
) -> Department:
    """Rename, move or recolour a department, or change its head; needs `If-Match`."""
    department = await structure.update_department(
        session, department_id, body, if_match, clock.today()
    )
    set_etag(response, department.version)
    return department


@org_router.get("/locations", name="list_locations")
async def list_locations(_reader: Reader, session: SessionDep, clock: ClockDep) -> list[Location]:
    """List offices with their headcounts."""
    return await structure.list_locations(session, clock.today())


@org_router.post(
    "/locations",
    name="create_location",
    status_code=HTTPStatus.CREATED,
    response_model=Location,
)
async def create_location(
    body: LocationCreate,
    _writer: Writer,
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Location | JSONResponse:
    """Create an office."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    location = await structure.create_location(session, body)
    await idempotency.save(session, HTTPStatus.CREATED, location)
    return location
