"""The grade ladder: grades in rank order, and the route that lists them (`/grades`).

The ladder is optional. While it has no rows, a grade is free text, as it was before the ladder
existed. Once it has rows, a person's grade must be one of them (422 `unknown-grade`), and a move
between two ranked grades is a promotion (rank up) or a demotion (rank down); any other change of
job is a transfer.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import SmallInteger, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.db import SessionDep
from verve.core.errors import ValidationFailed
from verve.core.models import Base
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.org.models import JobChange


class GradeRow(Base):
    """One grade of the ladder (migration 0012).

    Attributes:
        code: The grade, such as `L4`, as people's records name it.
        rank: Its place on the ladder: a higher rank is a more senior grade.
        name: What the grade is called, such as `Senior Engineer`.
        created_at: When it was added.
    """

    __tablename__ = "grades"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    code: Mapped[str] = mapped_column(primary_key=True)
    rank: Mapped[int] = mapped_column(SmallInteger, unique=True)
    name: Mapped[str]
    created_at: Mapped[datetime]


class Grade(BaseModel):
    """A grade of the ladder.

    Attributes:
        code: The grade, such as `L4`.
        rank: Its place on the ladder: a higher rank is a more senior grade.
        name: What the grade is called.
    """

    code: str
    rank: int
    name: str


class UnknownGrade(ValidationFailed):
    """The grade is not on the ladder (422)."""

    slug = "unknown-grade"
    title = "Unknown grade"


router = APIRouter(prefix="/grades", tags=["org"])

Reader = Annotated[Principal, require(Permission.DIRECTORY_READ)]


@router.get("", name="list_grades")
async def list_grades(_reader: Reader, session: SessionDep) -> list[Grade]:
    """List the grade ladder, lowest rank first; empty while grades are free text."""
    return await ladder(session)


async def ladder(session: AsyncSession) -> list[Grade]:
    """Return every grade of the ladder, lowest rank first."""
    rows = await session.scalars(select(GradeRow).order_by(GradeRow.rank))
    return [Grade(code=row.code, rank=row.rank, name=row.name) for row in rows]


async def ranks(session: AsyncSession) -> dict[str, int]:
    """Return the rank of every grade of the ladder, by code; empty while grades are free text."""
    rows = await session.execute(select(GradeRow.code, GradeRow.rank))
    return dict(rows.all())


async def check_grade(session: AsyncSession, grade: str, pointer: str) -> dict[str, int]:
    """Refuse a grade the ladder does not have, while the ladder has rows.

    Args:
        session: The session of the change.
        grade: The grade a person is to have.
        pointer: Where the grade is in the request, such as `/body/grade`.

    Returns:
        The ladder's ranks by code, as `ranks` returns them.

    Raises:
        UnknownGrade: If the ladder has rows and `grade` is not one of them.
    """
    ladder_ranks = await ranks(session)
    if ladder_ranks and grade not in ladder_ranks:
        codes = ", ".join(sorted(ladder_ranks, key=ladder_ranks.__getitem__))
        raise UnknownGrade.for_field(pointer, f"{grade} is not on the grade ladder ({codes}).")
    return ladder_ranks


def job_change_reason(old: str, new: str, ladder_ranks: Mapping[str, int]) -> JobChange:
    """Return how a change of job from grade `old` to grade `new` is recorded.

    Args:
        old: The grade before the change.
        new: The grade after it; the same as `old` when the grade does not change.
        ladder_ranks: The ladder's ranks by code; empty while grades are free text.

    Returns:
        `promotion` for a move up between two ranked grades, `demotion` for a move down, and
        `transfer` for any other change (no change of grade, or a grade off the ladder).
    """
    if old == new or old not in ladder_ranks or new not in ladder_ranks:
        return JobChange.TRANSFER
    return JobChange.PROMOTION if ladder_ranks[new] > ladder_ranks[old] else JobChange.DEMOTION
