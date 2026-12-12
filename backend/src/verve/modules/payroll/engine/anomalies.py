"""Checks on a computed month that HR should look at before a run goes for review.

Each check compares the month with last month's final payslip or with the person's records, and
raises an anomaly with the numbers behind it. Thresholds and severities come from the rules
file. A person the engine could not compute gets one `compute_error` anomaly and nothing else:
there is no payslip to check.

An anomaly's details are text, keys sorted: decimals as decimal strings, yes-or-no values as
`true` or `false`, counts as integers and months as `2026-09`.
"""

import uuid
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from verve.modules.payroll.engine.money import ZERO, decimal_text, exact
from verve.modules.payroll.engine.types import (
    Anomaly,
    AnomalyRule,
    AttendanceSummary,
    LineCode,
    PayrollInputError,
    Payslip,
    PreviousPayslip,
)
from verve.modules.payroll.rules import Rules

# Relative changes are shown to four places, such as 0.2500 for 25%.
CHANGE_PLACES: Final = Decimal("0.0001")


def _change(now: Decimal, before: Decimal) -> Decimal:
    """Return the change from `before` to `now` as a fraction of `before`, which is positive."""
    return (now - before) / before


def _change_text(change: Decimal) -> str:
    return decimal_text(change.quantize(CHANGE_PLACES, rounding=ROUND_HALF_UP))


def _flag(value: bool) -> str:
    return "true" if value else "false"


@exact
def detect_anomalies(  # noqa: PLR0913 - the month, then everything it is checked against
    current: Payslip | None,
    *,
    error: PayrollInputError | None,
    previous: PreviousPayslip | None,
    comp_changed: bool,
    attendance: AttendanceSummary,
    has_bank: bool,
    rules: Rules,
) -> tuple[Anomaly, ...]:
    """Run every check on a person's computed month.

    Args:
        current: The computed payslip, or `None` when the engine refused the person's inputs.
        error: The refusal, when there is no payslip; its `employee_id` names the person.
        previous: Last month's final payslip, if any.
        comp_changed: Whether a pay revision took effect since the start of last month.
        attendance: The month's days.
        has_bank: Whether a bank account is on record.
        rules: The rules, with the thresholds and severities.

    Returns:
        The anomalies, in the order of `AnomalyRule`.

    Raises:
        ValueError: If neither or both of a payslip and an error are given, or the error does
            not name the person.
    """
    if current is None:
        if error is None or error.employee_id is None:
            raise ValueError("Give the payslip, or the error that refused it with the person's id.")
        details = {"code": error.code, "message": error.message}
        return (_anomaly(error.employee_id, AnomalyRule.COMPUTE_ERROR, details, rules),)
    if error is not None:
        raise ValueError("Give a payslip or the error that refused it, not both.")
    found = _findings(
        current,
        previous=previous,
        comp_changed=comp_changed,
        attendance=attendance,
        has_bank=has_bank,
        rules=rules,
    )
    return tuple(_anomaly(current.employee_id, rule, details, rules) for rule, details in found)


def _anomaly(
    employee_id: uuid.UUID, rule: AnomalyRule, details: dict[str, str], rules: Rules
) -> Anomaly:
    return Anomaly(
        employee_id=employee_id,
        rule=rule,
        severity=rules.anomalies.severity(rule),
        details=dict(sorted(details.items())),
    )


def _findings(  # noqa: PLR0913 - the checks' inputs, passed on
    current: Payslip,
    *,
    previous: PreviousPayslip | None,
    comp_changed: bool,
    attendance: AttendanceSummary,
    has_bank: bool,
    rules: Rules,
) -> Iterator[tuple[AnomalyRule, dict[str, str]]]:
    checks = rules.anomalies
    if previous is not None and previous.net > ZERO and not comp_changed:
        change = _change(current.net, previous.net)
        if abs(change) > checks.net_change.threshold:
            yield (
                AnomalyRule.NET_CHANGE,
                {
                    "net": decimal_text(current.net),
                    "previous_net": decimal_text(previous.net),
                    "previous_period": previous.period.key,
                    "change": _change_text(change),
                    "threshold": decimal_text(checks.net_change.threshold),
                },
            )
    if current.net <= ZERO:
        yield AnomalyRule.NET_NOT_POSITIVE, {"net": decimal_text(current.net)}
    if attendance.lop_days > checks.lop_over.days:
        yield (
            AnomalyRule.LOP_OVER,
            {
                "lop_days": decimal_text(attendance.lop_days),
                "limit": decimal_text(checks.lop_over.days),
            },
        )
    tds = current.amount(LineCode.TDS)
    if previous is not None and previous.tds > ZERO:
        change = _change(tds, previous.tds)
        if change > checks.tds_jump.threshold:
            yield (
                AnomalyRule.TDS_JUMP,
                {
                    "tds": decimal_text(tds),
                    "previous_tds": decimal_text(previous.tds),
                    "previous_period": previous.period.key,
                    "change": _change_text(change),
                    "threshold": decimal_text(checks.tds_jump.threshold),
                },
            )
    if previous is not None and previous.esi_eligible != current.esi_eligible:
        yield (
            AnomalyRule.ESI_FLIP,
            {
                "esi_eligible": _flag(current.esi_eligible),
                "previous_esi_eligible": _flag(previous.esi_eligible),
                "previous_period": previous.period.key,
            },
        )
    if not has_bank:
        yield AnomalyRule.MISSING_BANK, {"has_bank": _flag(has_bank)}
    mismatch = attendance.raw_lop_days > attendance.eligible_days
    if mismatch or attendance.outside_employment_records:
        yield (
            AnomalyRule.PRORATION_MISMATCH,
            {
                "raw_lop_days": decimal_text(attendance.raw_lop_days),
                "eligible_days": decimal_text(attendance.eligible_days),
                "outside_employment_records": str(attendance.outside_employment_records),
            },
        )
