"""Salary structures: how an annual CTC splits into pay components; service and routes.

The routes live under `/payroll/structures` and need `payroll.run`. Creating accepts an
`Idempotency-Key`; an edit needs `If-Match` with the version that was read.

At most one structure is the default, which pay revisions without a structure use, and the
default is always active. Every write takes the same lock first, so two HR users making
different structures the default at the same moment take turns instead of breaking the
one-default index. Payslips keep the structure's name as it was, so an edit never changes a
final run.
"""

import uuid
from decimal import Decimal
from http import HTTPStatus
from typing import Annotated, Any, Final

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import SessionDep, violated_constraint
from verve.core.errors import Conflict, NotFound
from verve.core.etag import IfMatchDep, check_version, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.payroll.errors import StructureInvalid
from verve.modules.payroll.models import SalaryStructure as StructureRow
from verve.modules.payroll.schemas import (
    SalaryStructure,
    SalaryStructureCreate,
    SalaryStructureUpdate,
)

router = APIRouter(prefix="/payroll/structures", tags=["payroll"])

Runner = Annotated[Principal, require(Permission.PAYROLL_RUN)]

NAME_CONSTRAINT: Final = "uq_salary_structures_name"
NAME_TAKEN: Final = "Another salary structure has this name."
NO_ROOM: Final = (
    "Basic and HRA must leave room for the special allowance and the employer's PF: "
    "basic_pct * (1 + hra_pct_of_basic) must stay below 1."
)
SNAPSHOT_FIELDS: Final = (
    "name",
    "basic_pct",
    "hra_pct_of_basic",
    "employer_pf_in_ctc",
    "is_default",
    "active",
)


# Service


async def list_structures(session: AsyncSession) -> list[SalaryStructure]:
    """Return every salary structure: the default first, then by name."""
    rows = await session.scalars(
        select(StructureRow).order_by(StructureRow.is_default.desc(), StructureRow.name)
    )
    return [to_structure(row) for row in rows]


async def create_structure(session: AsyncSession, body: SalaryStructureCreate) -> SalaryStructure:
    """Add an active salary structure; a new default replaces the old one.

    Raises:
        StructureInvalid: If basic and HRA leave no room for the special allowance.
        Conflict: If another structure has the same name.
    """
    _check_room(body.basic_pct, body.hra_pct_of_basic)
    await _lock(session)
    if body.is_default:
        await _unset_default(session)
    row = StructureRow(
        name=body.name,
        basic_pct=body.basic_pct,
        hra_pct_of_basic=body.hra_pct_of_basic,
        employer_pf_in_ctc=body.employer_pf_in_ctc,
        is_default=body.is_default,
        active=True,
    )
    session.add(row)
    await _flush(session)
    await audit.record(
        session,
        action="salary_structure.created",
        entity_type="salary_structure",
        entity_id=row.id,
        after=_snapshot(row),
    )
    return to_structure(row)


async def update_structure(
    session: AsyncSession,
    structure_id: uuid.UUID,
    body: SalaryStructureUpdate,
    expected_versions: frozenset[int],
) -> SalaryStructure:
    """Change a salary structure; only the fields sent change.

    Raises:
        NotFound: If there is no such structure.
        PreconditionFailed: If it changed since the caller read it.
        StructureInvalid: If the change leaves no room for the special allowance, takes away
            the only default, or makes an inactive structure the default.
        Conflict: If another structure has the new name.
    """
    await _lock(session)
    row = await session.get(StructureRow, structure_id, with_for_update=True)
    if row is None:
        raise NotFound("There is no such salary structure.")
    check_version(expected_versions, row.version)
    changes = body.model_dump(exclude_unset=True)
    before = _snapshot(row)
    after = before | changes
    _check_change(before, after)
    if after["is_default"] and not before["is_default"]:
        await _unset_default(session)
    for field, value in changes.items():
        setattr(row, field, value)
    old, new = audit.changed_fields(before, _snapshot(row))
    if new:
        await _flush(session)
        await audit.record(
            session,
            action="salary_structure.updated",
            entity_type="salary_structure",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return to_structure(row)


def to_structure(row: StructureRow) -> SalaryStructure:
    """Build the response body of a salary structure."""
    return SalaryStructure(
        id=row.id,
        name=row.name,
        basic_pct=row.basic_pct,
        hra_pct_of_basic=row.hra_pct_of_basic,
        employer_pf_in_ctc=row.employer_pf_in_ctc,
        is_default=row.is_default,
        active=row.active,
        version=row.version,
    )


def _check_room(basic_pct: Decimal, hra_pct_of_basic: Decimal) -> None:
    if basic_pct * (1 + hra_pct_of_basic) >= 1:
        raise StructureInvalid.for_field("/body/basic_pct", NO_ROOM)


def _check_change(before: dict[str, Any], after: dict[str, Any]) -> None:
    """Refuse a change that breaks a structure's rules, before anything is written."""
    _check_room(after["basic_pct"], after["hra_pct_of_basic"])
    if before["is_default"] and not after["is_default"]:
        raise StructureInvalid.for_field(
            "/body/is_default",
            "There is always a default structure: make another one the default instead.",
        )
    if after["is_default"] and not after["active"]:
        raise StructureInvalid.for_field("/body/active", "The default structure must be active.")


async def _lock(session: AsyncSession) -> None:
    """Take the structures' lock until the transaction ends; writers take turns."""
    key = func.hashtextextended("verve.salary_structures", 0)
    await session.execute(select(func.pg_advisory_xact_lock(key)))


async def _unset_default(session: AsyncSession) -> None:
    """Make the current default an ordinary structure, before another one becomes the default."""
    current = await session.scalar(
        select(StructureRow).where(StructureRow.is_default).with_for_update()
    )
    if current is None:
        return
    current.is_default = False
    # Written now, so the one-default index never sees the old and the new default together.
    await session.flush()
    await audit.record(
        session,
        action="salary_structure.updated",
        entity_type="salary_structure",
        entity_id=current.id,
        before={"is_default": True},
        after={"is_default": False},
    )


async def _flush(session: AsyncSession) -> None:
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == NAME_CONSTRAINT:
            raise Conflict(NAME_TAKEN) from exc
        raise


def _snapshot(row: StructureRow) -> dict[str, Any]:
    return {field: getattr(row, field) for field in SNAPSHOT_FIELDS}


# Routes


@router.get("", name="list_salary_structures")
async def list_salary_structures(_runner: Runner, session: SessionDep) -> list[SalaryStructure]:
    """List every salary structure, the default first, then by name."""
    return await list_structures(session)


@router.post(
    "",
    name="create_salary_structure",
    status_code=HTTPStatus.CREATED,
    response_model=SalaryStructure,
)
async def create_salary_structure(
    body: SalaryStructureCreate,
    _runner: Runner,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> SalaryStructure | JSONResponse:
    """Add a salary structure; a new default replaces the old one."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    structure = await create_structure(session, body)
    await idempotency.save(session, HTTPStatus.CREATED, structure)
    set_etag(response, structure.version)
    return structure


@router.patch("/{structure_id}", name="update_salary_structure")
async def update_salary_structure(
    structure_id: uuid.UUID,
    body: SalaryStructureUpdate,
    _runner: Runner,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> SalaryStructure:
    """Change a salary structure; needs `If-Match`. Final payroll runs keep their figures."""
    structure = await update_structure(session, structure_id, body, if_match)
    set_etag(response, structure.version)
    return structure
