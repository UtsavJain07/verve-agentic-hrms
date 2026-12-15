"""Shapes several tools' results share: a person as the directory shows them, and an absence."""

from datetime import date

from verve.ai.tools.base import ToolValue
from verve.ai.tools.render import date_span, person
from verve.modules.leave.schemas import Absence
from verve.modules.org.schemas import EmployeeCard


class PersonLine(ToolValue):
    """A person as the public directory shows them.

    Attributes:
        code: Their employee code.
        name: Their full name.
        title: Their job title.
        department: Their department.
        office: The city of their office.
        manager: Their manager's name, if they have one.
        manager_code: Their manager's code.
        email: Their work email.
    """

    code: str
    name: str
    title: str
    department: str
    office: str
    manager: str | None = None
    manager_code: str | None = None
    email: str

    @property
    def label(self) -> str:
        """The person as "Priya Nair (EMP-0042)"."""
        return person(self.name, self.code)

    def line(self) -> str:
        """Return the person on one line, as the model reads them."""
        reports = (
            f"; reports to {person(self.manager, self.manager_code)}"
            if self.manager and self.manager_code
            else ""
        )
        return (
            f"{self.label}: {self.title}, {self.department}, {self.office}{reports}; {self.email}"
        )


def person_line(card: EmployeeCard) -> PersonLine:
    """Return a directory card as a person line."""
    return PersonLine(
        code=card.code,
        name=card.name,
        title=card.title,
        department=card.department.name,
        office=card.location.city,
        manager=card.manager.name if card.manager else None,
        manager_code=card.manager.code if card.manager else None,
        email=card.work_email,
    )


class AbsenceLine(ToolValue):
    """Someone who is out, from the public availability: who, when, and whether it is agreed.

    Attributes:
        code: Their employee code.
        name: Their name.
        department: Their department.
        first_day: The first day they are out.
        last_day: The last day they are out.
        half_day_start: Whether only the second half of the first day is off.
        half_day_end: Whether only the first half of the last day is off.
        status: `approved`, or `pending` while it waits for a decision.
    """

    code: str
    name: str
    department: str
    first_day: date
    last_day: date
    half_day_start: bool
    half_day_end: bool
    status: str

    def line(self) -> str:
        """Return the absence on one line."""
        halves = []
        if self.half_day_start:
            halves.append("from the afternoon of the first day")
        if self.half_day_end:
            halves.append("until noon on the last day")
        detail = f" ({', '.join(halves)})" if halves else ""
        return (
            f"{person(self.name, self.code)}, {self.department}, is out "
            f"{date_span(self.first_day, self.last_day)}{detail}, {self.status}."
        )


def absence_line(absence: Absence) -> AbsenceLine:
    """Return a public absence as an absence line."""
    return AbsenceLine(
        code=absence.employee.code,
        name=absence.employee.name,
        department=absence.employee.department.name,
        first_day=absence.starts_on,
        last_day=absence.ends_on,
        half_day_start=absence.half_day_start,
        half_day_end=absence.half_day_end,
        status=absence.status.value,
    )
