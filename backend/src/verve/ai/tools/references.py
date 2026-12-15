"""Turning what the model wrote ("Rohan", "EMP-0042", "LV-0042", "H2 2026") into records.

A reference resolves inside the asker's scope: people over the public directory, which every
signed-in person may read; everything else through the services, under row-level security. One
match is the record; several are `Ambiguous` with at most five candidates, and the tool never
guesses; none is `not_found`, in the same words whether the record is missing or hidden. A
reference never proves visibility: private reads still go through the services, whose checks
and policies decide.
"""

import re
import unicodedata
import uuid
from collections.abc import Callable, Sequence
from datetime import date
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.tools.base import MAX_CANDIDATES, ToolCandidate, ToolContext, ToolError, ToolErrorKind
from verve.core.errors import NotFound
from verve.modules.approvals.models import Approval, ApprovalStatus, SubjectType
from verve.modules.leave.models import LeaveRequest
from verve.modules.leave.models import LeaveType as LeaveTypeRow
from verve.modules.org.cards import card_from_row, card_query
from verve.modules.org.models import Employee
from verve.modules.org.schemas import Department, EmployeeCard, PeopleSort
from verve.modules.org.service import PeopleFilters, list_people
from verve.modules.org.structure import list_departments
from verve.modules.payroll.payslips import list_payslips
from verve.modules.performance.models import CycleStatus
from verve.modules.performance.schemas import ReviewCycle
from verve.modules.performance.service import list_cycles
from verve.modules.recruiting.requisitions import list_requisitions
from verve.modules.recruiting.schemas import RequisitionCard
from verve.modules.time.models import Regularisation

# Words that mean the asker.
SELF_WORDS: Final = frozenset({"me", "my", "i", "myself", "mine", "self"})
EMPLOYEE_CODE: Final = re.compile(r"^EMP-\d{4,}$", re.IGNORECASE)
LEAVE_CODE: Final = re.compile(r"^LV-\d{4,}$", re.IGNORECASE)
# A correction has no code of its own: it is the person's code and the day, `RG-EMP-0042-20261020`.
CORRECTION_CODE: Final = re.compile(r"^RG-(EMP-\d{4,})-(\d{8})$", re.IGNORECASE)
MONTH: Final = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# Enough of the directory to find every person a name could mean.
NAME_SEARCH_LIMIT: Final = 50
LISTING_LIMIT: Final = 100
NOT_FOUND_WORDS: Final = "Nothing matches that, or it is not visible to you."


class Ambiguous(ToolError):
    """A reference that could mean several records; the model asks the asker which.

    Args:
        what: What was looked for, such as "person".
        candidates: The records it could mean (the first 5 are kept).
    """

    def __init__(self, what: str, candidates: Sequence[ToolCandidate]) -> None:
        shown = tuple(candidates[:MAX_CANDIDATES])
        super().__init__(
            ToolErrorKind.AMBIGUOUS,
            f"Several records match that {what}; ask which one is meant.",
            candidates=shown,
        )


def not_found() -> ToolError:
    """Return the failure of a reference that matches nothing the asker may see."""
    return ToolError(ToolErrorKind.NOT_FOUND, NOT_FOUND_WORDS)


def fold(text: str) -> str:
    """Return text folded for matching: accents removed, case folded, spaces squeezed."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def correction_code(employee_code: str, day: date) -> str:
    """Return the reference of a person's correction of a day, `RG-EMP-0042-20261020`."""
    return f"RG-{employee_code}-{day:%Y%m%d}"


def person_candidate(card: EmployeeCard) -> ToolCandidate:
    """Return a person as a candidate of an ambiguous reference."""
    return ToolCandidate(
        code=card.code, name=card.name, title=card.title, department=card.department.name
    )


# People


async def resolve_person(session: AsyncSession, ctx: ToolContext, ref: str) -> EmployeeCard:
    """Return the person a reference means: "me", an employee code, a work email or a name.

    Names are matched over the public directory, case and accents folded: a full name that
    matches exactly wins; otherwise every word of the reference must start a word of the name.

    Raises:
        ToolError: `not_found` when nobody matches, `ambiguous` (an `Ambiguous`) when several do.
    """
    text = ref.strip()
    folded = fold(text)
    if folded in SELF_WORDS:
        return await own_card(session, ctx)
    if EMPLOYEE_CODE.fullmatch(text):
        return _only(await _people(session, text.upper()), lambda card: card.code == text.upper())
    if "@" in text:
        return _only(
            await _people(session, folded), lambda card: card.work_email.casefold() == folded
        )
    cards = await _people(session, folded)
    exact = [card for card in cards if _name_words(card) == folded.split()]
    if exact:
        return _single(exact, "person")
    words = folded.split()
    return _single([card for card in cards if _starts_words(words, card)], "person")


async def own_card(session: AsyncSession, ctx: ToolContext) -> EmployeeCard:
    """Return the asker's own card.

    Raises:
        ToolError: `not_found` when the asker has no employee record.
    """
    employee_id = ctx.principal.employee_id
    if employee_id is None:
        raise not_found()
    row = (await session.execute(card_query().where(Employee.id == employee_id))).first()
    if row is None:
        raise not_found()
    return card_from_row(row)


async def _people(session: AsyncSession, query: str) -> list[EmployeeCard]:
    cards, _ = await list_people(
        session,
        PeopleFilters(q=query),
        sort=PeopleSort.NAME,
        cursor=None,
        limit=NAME_SEARCH_LIMIT,
    )
    return cards


def _name_words(card: EmployeeCard) -> list[str]:
    return fold(card.name).split()


def _starts_words(words: Sequence[str], card: EmployeeCard) -> bool:
    """Whether every word of the reference starts a word of the person's name."""
    names = _name_words(card) + fold(card.preferred_name or "").split()
    return all(any(name.startswith(word) for name in names) for word in words)


def _only(cards: Sequence[EmployeeCard], matches: Callable[[EmployeeCard], bool]) -> EmployeeCard:
    return _single([card for card in cards if matches(card)], "person")


def _single(cards: Sequence[EmployeeCard], what: str) -> EmployeeCard:
    if not cards:
        raise not_found()
    if len(cards) > 1:
        raise Ambiguous(what, [person_candidate(card) for card in cards])
    return cards[0]


async def resolve_department(session: AsyncSession, ref: str) -> Department:
    """Return the department a reference means: its code ("ENG") or its name.

    Raises:
        ToolError: `not_found` or `ambiguous`.
    """
    folded = fold(ref)
    departments = await list_departments(session)
    exact = [d for d in departments if fold(d.code) == folded or fold(d.name) == folded]
    found = exact or [d for d in departments if folded in fold(d.name)]
    if not found:
        raise not_found()
    if len(found) > 1:
        raise Ambiguous("department", [ToolCandidate(code=d.code, name=d.name) for d in found])
    return found[0]


# Leave and approvals


async def resolve_leave_type(session: AsyncSession, code: str) -> LeaveTypeRow:
    """Return the leave type of a code such as `CL`.

    Raises:
        ToolError: `invalid_args`, naming the codes there are, when there is no such type.
    """
    rows = (await session.scalars(select(LeaveTypeRow).order_by(LeaveTypeRow.code))).all()
    for row in rows:
        if row.code == code.strip().upper():
            return row
    codes = ", ".join(row.code for row in rows if row.active)
    raise ToolError(
        ToolErrorKind.INVALID_ARGS, f"There is no leave type {code}; the codes are {codes}."
    )


async def resolve_leave_request(session: AsyncSession, ref: str) -> LeaveRequest:
    """Return the leave request of a code such as `LV-0042`, if the asker may see it.

    Raises:
        ToolError: `not_found` when there is no such request in the asker's sight.
    """
    if not LEAVE_CODE.fullmatch(ref.strip()):
        raise not_found()
    found = await session.scalar(
        select(LeaveRequest).where(LeaveRequest.code == ref.strip().upper())
    )
    if found is None:
        raise not_found()
    return found


async def resolve_approval(session: AsyncSession, ctx: ToolContext, ref: str) -> Approval:
    """Return the approval a reference means, among those the asker may see.

    The reference is the request it decides (`LV-0042`, or `RG-EMP-0042-20261020` for an
    attendance correction), or the person who asked (a name, code or email), whose pending
    leave or correction waiting for the asker is meant.

    Raises:
        ToolError: `not_found` or `ambiguous`.
    """
    text = ref.strip()
    if LEAVE_CODE.fullmatch(text):
        request = await resolve_leave_request(session, text)
        return await _approval_of(session, SubjectType.LEAVE_REQUEST, [request.id])
    correction = CORRECTION_CODE.fullmatch(text)
    if correction is not None:
        ids = await _corrections_of(session, correction.group(1).upper(), correction.group(2))
        return await _approval_of(session, SubjectType.REGULARISATION, ids)
    person = await resolve_person(session, ctx, text)
    return await _waiting_from(session, ctx, person)


async def _approval_of(
    session: AsyncSession, subject_type: SubjectType, subject_ids: Sequence[uuid.UUID]
) -> Approval:
    """Return the latest approval of the subjects, preferring one still pending."""
    if not subject_ids:
        raise not_found()
    rows = (
        await session.scalars(
            select(Approval)
            .where(Approval.subject_type == subject_type, Approval.subject_id.in_(subject_ids))
            .order_by(Approval.id.desc())
        )
    ).all()
    pending = [row for row in rows if row.status is ApprovalStatus.PENDING]
    chosen = pending or list(rows)
    if not chosen:
        raise not_found()
    return chosen[0]


async def _corrections_of(session: AsyncSession, code: str, day: str) -> list[uuid.UUID]:
    work_date = date(int(day[:4]), int(day[4:6]), int(day[6:]))
    rows = await session.scalars(
        select(Regularisation.id)
        .join(Employee, Employee.id == Regularisation.employee_id)
        .where(Employee.code == code, Regularisation.work_date == work_date)
    )
    return list(rows)


async def _waiting_from(session: AsyncSession, ctx: ToolContext, person: EmployeeCard) -> Approval:
    """Return the one leave or correction approval of `person` waiting for the asker."""
    rows = (
        await session.scalars(
            select(Approval)
            .where(
                Approval.requested_by == person.id,
                Approval.status == ApprovalStatus.PENDING,
                Approval.approver_id == ctx.principal.employee_id,
                Approval.subject_type.in_([SubjectType.LEAVE_REQUEST, SubjectType.REGULARISATION]),
            )
            .order_by(Approval.id)
        )
    ).all()
    if not rows:
        raise not_found()
    if len(rows) > 1:
        candidates = [await approval_candidate(session, row, person) for row in rows]
        raise Ambiguous("request", candidates)
    return rows[0]


async def approval_candidate(
    session: AsyncSession, approval: Approval, person: EmployeeCard
) -> ToolCandidate:
    """Return an approval as a candidate: its reference, who asked, and what for."""
    return ToolCandidate(
        code=await approval_reference(session, approval, person.code),
        name=person.name,
        title=approval.subject_type.value.replace("_", " "),
        department=person.department.name,
    )


async def approval_reference(session: AsyncSession, approval: Approval, employee_code: str) -> str:
    """Return the reference the model uses for an approval: its request's code."""
    if approval.subject_type is SubjectType.LEAVE_REQUEST:
        code = await session.scalar(
            select(LeaveRequest.code).where(LeaveRequest.id == approval.subject_id)
        )
        return code or employee_code
    if approval.subject_type is SubjectType.REGULARISATION:
        day = await session.scalar(
            select(Regularisation.work_date).where(Regularisation.id == approval.subject_id)
        )
        return correction_code(employee_code, day) if day is not None else employee_code
    return approval.subject_type.value


# Pay, recruiting and reviews


async def resolve_payslip(session: AsyncSession, ctx: ToolContext, month: str | None) -> uuid.UUID:
    """Return the id of the asker's own released payslip of a month (`2026-09`), or the latest.

    Raises:
        ToolError: `not_found` when the asker has no such payslip.
    """
    principal = ctx.principal
    if principal.employee_id is None:
        raise not_found()
    try:
        items, _ = await list_payslips(
            session,
            principal,
            employee_id=principal.employee_id,
            fy=None,
            break_glass_reason=None,
            cursor=None,
            limit=LISTING_LIMIT,
        )
    except NotFound as missing:
        raise not_found() from missing
    found = [item for item in items if month is None or item.period == month]
    if not found:
        raise not_found()
    return found[0].id


async def resolve_requisition(session: AsyncSession, ctx: ToolContext, ref: str) -> RequisitionCard:
    """Return the requisition a title means, among those the asker works on.

    "Backend Engineer (Pune)" picks the one in that city when several share the title.

    Raises:
        ToolError: `not_found` or `ambiguous`.
    """
    cards, _ = await list_requisitions(
        session, ctx.principal, status=None, department_id=None, cursor=None, limit=LISTING_LIMIT
    )
    folded = fold(ref)
    labelled = [card for card in cards if fold(requisition_label(card)) == folded]
    exact = labelled or [card for card in cards if fold(card.title) == folded]
    found = exact or [card for card in cards if folded in fold(card.title)]
    if not found:
        raise not_found()
    if len(found) > 1:
        raise Ambiguous(
            "job opening",
            [
                ToolCandidate(
                    code=requisition_label(card),
                    name=card.title,
                    title=card.location.city,
                    department=card.department.name,
                )
                for card in found
            ],
        )
    return found[0]


def requisition_label(card: RequisitionCard) -> str:
    """Return how a requisition is named to the model: "Backend Engineer (Pune)"."""
    return f"{card.title} ({card.location.city})"


async def resolve_cycle(session: AsyncSession, ref: str | None) -> ReviewCycle | None:
    """Return the review cycle a name such as "H2 2026" means; by default the active one.

    Without a name and with no active cycle, the latest cycle; `None` when there is none.

    Raises:
        ToolError: `not_found` when no cycle has that name.
    """
    cycles = await list_cycles(session)
    if ref is None:
        active = [cycle for cycle in cycles if cycle.status is CycleStatus.ACTIVE]
        chosen = active or cycles
        return chosen[0] if chosen else None
    folded = fold(ref)
    for cycle in cycles:
        if fold(cycle.name) == folded:
            return cycle
    raise not_found()
