"""How a day's attendance is named: worked days by their minutes, other days by the calendar."""

from datetime import date
from typing import Final

import pytest

from verve.modules.time.models import AttendanceStatus, WorkMode
from verve.modules.time.service import derived_status, worked_status

TODAY: Final = date(2026, 10, 26)
JOINED: Final = date(2024, 4, 1)


@pytest.mark.parametrize(
    ("minutes", "mode", "half_day_leave", "status"),
    [
        (540, WorkMode.OFFICE, False, AttendanceStatus.PRESENT),
        (540, WorkMode.WFH, False, AttendanceStatus.WFH),
        (240, WorkMode.OFFICE, False, AttendanceStatus.PRESENT),
        (239, WorkMode.OFFICE, False, AttendanceStatus.HALF_DAY),
        (540, WorkMode.OFFICE, True, AttendanceStatus.HALF_DAY),
        (480, None, False, AttendanceStatus.PRESENT),
    ],
)
def test_a_worked_day_is_named_by_its_minutes_and_mode(
    minutes: int, mode: WorkMode | None, half_day_leave: bool, status: AttendanceStatus
) -> None:
    assert worked_status(minutes, mode, half_day_leave=half_day_leave) is status


@pytest.mark.parametrize(
    ("day", "holiday", "left_on", "status"),
    [
        (date(2026, 10, 23), False, None, AttendanceStatus.ABSENT),
        (date(2026, 10, 24), False, None, AttendanceStatus.WEEKEND),
        (date(2026, 10, 20), True, None, AttendanceStatus.HOLIDAY),
        (TODAY, False, None, None),
        (date(2026, 10, 30), False, None, None),
        (date(2024, 3, 29), False, None, None),
        (date(2026, 10, 23), False, date(2026, 10, 22), None),
        (date(2026, 10, 22), False, date(2026, 10, 22), AttendanceStatus.ABSENT),
    ],
)
def test_a_day_without_a_record_is_named_by_the_calendar(
    day: date, holiday: bool, left_on: date | None, status: AttendanceStatus | None
) -> None:
    named = derived_status(day, today=TODAY, joined_on=JOINED, left_on=left_on, holiday=holiday)

    assert named is status
