"""The engine's results as the payroll tables store them: JSON with every amount as text.

A payslip line's basis is stored flat, `dict[str, str]` like an anomaly's details: a nested
value gets a dotted key (`rounding.step`, `segments.0.from`), true and false become `"true"` and
`"false"`, an integer its digits, and a null value is left out. A payslip's tax projection keeps
`months_left` as a number and every amount as decimal text. A run's totals list each department,
by name, and each payslip line, in payslip order, with the fields the API reads.
"""

import uuid
from collections.abc import Mapping
from decimal import Decimal

from verve.modules.payroll.engine.money import decimal_text
from verve.modules.payroll.engine.types import Json, RunSummary, TaxProjection

type Record = dict[str, str | int]
"""A JSON object whose values are text, or whole numbers for counts."""

TAX_AMOUNTS = (
    "projected_income",
    "standard_deduction",
    "taxable_income",
    "slab_tax",
    "rebate",
    "marginal_relief",
    "surcharge",
    "cess",
    "annual_tax",
    "tds_to_date",
    "tds",
)


def basis_record(basis: Mapping[str, Json]) -> dict[str, str]:
    """Return a line's basis flattened to text, with dotted keys for nested values."""
    flat: dict[str, str] = {}
    _flatten(basis, "", flat)
    return flat


def _flatten(value: Json, key: str, flat: dict[str, str]) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        flat[key] = "true" if value else "false"
    elif isinstance(value, int | str):
        flat[key] = str(value)
    elif isinstance(value, Mapping):
        for name, item in value.items():
            _flatten(item, f"{key}.{name}" if key else name, flat)
    else:
        for index, item in enumerate(value):
            _flatten(item, f"{key}.{index}", flat)


def tax_record(tax: TaxProjection) -> Record:
    """Return a payslip's tax projection: amounts as decimal text, the months left a number."""
    record: Record = {name: decimal_text(getattr(tax, name)) for name in TAX_AMOUNTS}
    record["months_left"] = tax.months_left
    return record


def _amounts(**amounts: Decimal) -> dict[str, str]:
    return {name: decimal_text(amount) for name, amount in amounts.items()}


def department_records(summary: RunSummary, names: Mapping[uuid.UUID, str]) -> list[Record]:
    """Return a run's totals per department, by department name.

    Args:
        summary: The run's totals.
        names: Each department's name, by id.

    Raises:
        KeyError: If a department has no name.
    """
    ordered = sorted(
        summary.by_department, key=lambda item: (names[item.department_id], item.department_id)
    )
    return [
        {
            "department_id": str(item.department_id),
            "department_name": names[item.department_id],
            "employees": item.employees,
            **_amounts(
                gross=item.gross,
                deductions=item.deductions,
                net=item.net,
                employer=item.employer,
                ctc=item.ctc,
            ),
        }
        for item in ordered
    ]


def component_records(summary: RunSummary) -> list[Record]:
    """Return a run's total of each payslip line, in payslip order."""
    return [
        {
            "kind": item.kind.value,
            "code": item.code.value,
            "label": item.label,
            "employees": item.employees,
            "amount": decimal_text(item.amount),
        }
        for item in summary.by_component
    ]
