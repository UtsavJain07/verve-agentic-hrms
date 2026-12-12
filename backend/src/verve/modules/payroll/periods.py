"""Months and financial years as payroll names them: `2026-10` and `FY2026-27`.

A financial year runs from April to March; the rules book knows each year without the `FY`
prefix (`2026-27`).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Self

FIRST_MONTH_OF_YEAR: Final = 4
FY_PREFIX: Final = "FY"
MONTHS_IN_YEAR: Final = 12


@dataclass(frozen=True, slots=True, order=True)
class Month:
    """One calendar month.

    Attributes:
        year: The year, such as 2026.
        month: The month, 1 to 12.
    """

    year: int
    month: int

    @classmethod
    def parse(cls, period: str) -> Self:
        """Return the month of a period such as `2026-10`.

        Raises:
            ValueError: If it is not a month in that form.
        """
        year, month = period.split("-")
        parsed = cls(int(year), int(month))
        if len(year) != len("2026") or not 1 <= parsed.month <= MONTHS_IN_YEAR:
            raise ValueError(f"{period!r} is not a month such as 2026-10")
        return parsed

    @classmethod
    def of(cls, day: date) -> Self:
        """Return the month `day` falls in."""
        return cls(day.year, day.month)

    @property
    def key(self) -> str:
        """The period, such as `2026-10`."""
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def start(self) -> date:
        """Its first day."""
        return date(self.year, self.month, 1)

    @property
    def end(self) -> date:
        """Its last day."""
        return self.next().start - timedelta(days=1)

    @property
    def fy(self) -> str:
        """Its financial year, such as `FY2026-27`."""
        first = self.year if self.month >= FIRST_MONTH_OF_YEAR else self.year - 1
        return f"{FY_PREFIX}{first:04d}-{(first + 1) % 100:02d}"

    @property
    def label(self) -> str:
        """The month as people read it, such as `October 2026`."""
        return f"{self.start:%B} {self.year}"

    def previous(self) -> Self:
        """Return the month before this one."""
        if self.month == 1:
            return type(self)(self.year - 1, MONTHS_IN_YEAR)
        return type(self)(self.year, self.month - 1)

    def next(self) -> Self:
        """Return the month after this one."""
        if self.month == MONTHS_IN_YEAR:
            return type(self)(self.year + 1, 1)
        return type(self)(self.year, self.month + 1)


def book_year(fy: str) -> str:
    """Return the rules book's name of a financial year: `FY2026-27` gives `2026-27`."""
    return fy.removeprefix(FY_PREFIX)


def month_label(period: str) -> str:
    """Return a period as people read it, such as `October 2026`; unknown forms as they are."""
    try:
        return Month.parse(period).label
    except ValueError:
        return period
