"""The engine's results as the payroll tables store them: flat bases, tax and totals as text."""

import json
import uuid
from decimal import Decimal
from typing import Final

import pytest

from verve.modules.payroll.engine.records import (
    TAX_AMOUNTS,
    basis_record,
    component_records,
    department_records,
    tax_record,
)
from verve.modules.payroll.engine.types import (
    ComponentTotals,
    DepartmentTotals,
    Json,
    LineCode,
    LineKind,
    RunSummary,
    TaxProjection,
)

ENGINEERING: Final = uuid.UUID(int=20)
SUPPORT: Final = uuid.UUID(int=21)
NAMES: Final = {ENGINEERING: "Engineering", SUPPORT: "Customer Support"}


def department(department_id: uuid.UUID, employees: int, gross: str) -> DepartmentTotals:
    return DepartmentTotals(
        department_id=department_id,
        employees=employees,
        gross=Decimal(gross),
        deductions=Decimal("100.00"),
        net=Decimal(gross) - Decimal("100.00"),
        employer=Decimal("1800.00"),
        ctc=Decimal(gross) + Decimal("1800.00"),
    )


def component(
    kind: LineKind, code: LineCode, label: str, amount: str, employees: int
) -> ComponentTotals:
    return ComponentTotals(
        kind=kind, code=code, label=label, amount=Decimal(amount), employees=employees
    )


SUMMARY: Final = RunSummary(
    employees=3,
    gross=Decimal("90000.00"),
    deductions=Decimal("200.00"),
    net=Decimal("89800.00"),
    employer=Decimal("3600.00"),
    ctc=Decimal("93600.00"),
    lop_days=Decimal("0.5"),
    # As the engine lists them: by department id, Engineering before Customer Support.
    by_department=(department(ENGINEERING, 2, "60000.00"), department(SUPPORT, 1, "30000.00")),
    by_component=(
        component(LineKind.EARNING, LineCode.BASIC, "Basic", "45000.00", 3),
        component(LineKind.DEDUCTION, LineCode.PF_EE, "Provident fund", "5400.00", 3),
        component(LineKind.EMPLOYER, LineCode.ESI_ER, "Employer ESI", "975.00", 1),
    ),
)


# A line's basis


@pytest.mark.parametrize(
    ("basis", "flat"),
    [
        ({"rate": "0.12", "base": "15000.00"}, {"rate": "0.12", "base": "15000.00"}),
        ({"in_ctc": True, "capped": False}, {"in_ctc": "true", "capped": "false"}),
        ({"days": 16, "months_left": 0}, {"days": "16", "months_left": "0"}),
        ({"cap": None, "rate": "0.12"}, {"rate": "0.12"}),
        (
            {"rounding": {"mode": "half_up", "step": "1"}},
            {"rounding.mode": "half_up", "rounding.step": "1"},
        ),
        (
            {"segments": [{"from": "2026-09-01", "days": 16}, {"from": "2026-09-17", "days": 14}]},
            {
                "segments.0.from": "2026-09-01",
                "segments.0.days": "16",
                "segments.1.from": "2026-09-17",
                "segments.1.days": "14",
            },
        ),
        ({"segments": [], "band": {}, "source": "s.192"}, {"source": "s.192"}),
        ({}, {}),
    ],
)
def test_a_basis_is_stored_flat_as_text(basis: dict[str, Json], flat: dict[str, str]) -> None:
    assert basis_record(basis) == flat


def test_a_flat_basis_keeps_its_keys_in_order() -> None:
    record = basis_record({"z": "1", "a": {"y": "2", "b": "3"}})

    assert list(record) == ["z", "a.y", "a.b"]


# A payslip's tax

TAX: Final = TaxProjection(
    projected_income=Decimal("1770640.00"),
    standard_deduction=Decimal(75000),
    taxable_income=Decimal("1.69564E+6"),
    slab_tax=Decimal("139128.00"),
    rebate=Decimal("0.00"),
    marginal_relief=Decimal(0),
    surcharge=Decimal(0),
    cess=Decimal("5565.12"),
    annual_tax=Decimal("1.4469E+5"),
    tds_to_date=Decimal("60965.00"),
    months_left=7,
    tds=Decimal(11961),
)


def test_a_tax_projection_keeps_months_left_a_number_and_amounts_text() -> None:
    record = tax_record(TAX)

    assert list(record) == [*TAX_AMOUNTS, "months_left"]
    assert record["months_left"] == 7
    assert {name: Decimal(str(record[name])) for name in TAX_AMOUNTS} == {
        name: getattr(TAX, name) for name in TAX_AMOUNTS
    }


def test_tax_amounts_are_never_in_exponent_form() -> None:
    record = tax_record(TAX)

    assert (record["taxable_income"], record["annual_tax"]) == ("1695640", "144690")
    assert (record["projected_income"], record["tds"]) == ("1770640.00", "11961")
    assert json.loads(json.dumps(record)) == record


# A run's totals


def test_departments_are_listed_by_name_with_amounts_as_text() -> None:
    assert department_records(SUMMARY, NAMES) == [
        {
            "department_id": str(SUPPORT),
            "department_name": "Customer Support",
            "employees": 1,
            "gross": "30000.00",
            "deductions": "100.00",
            "net": "29900.00",
            "employer": "1800.00",
            "ctc": "31800.00",
        },
        {
            "department_id": str(ENGINEERING),
            "department_name": "Engineering",
            "employees": 2,
            "gross": "60000.00",
            "deductions": "100.00",
            "net": "59900.00",
            "employer": "1800.00",
            "ctc": "61800.00",
        },
    ]


def test_departments_with_the_same_name_keep_a_fixed_order() -> None:
    twins = {ENGINEERING: "Engineering", SUPPORT: "Engineering"}

    listed = department_records(SUMMARY, twins)

    assert [record["department_id"] for record in listed] == [str(ENGINEERING), str(SUPPORT)]


def test_a_department_without_a_name_is_refused() -> None:
    with pytest.raises(KeyError):
        department_records(SUMMARY, {ENGINEERING: "Engineering"})


def test_components_keep_the_payslip_order_with_their_kind_and_code() -> None:
    assert component_records(SUMMARY) == [
        {
            "kind": "earning",
            "code": "BASIC",
            "label": "Basic",
            "employees": 3,
            "amount": "45000.00",
        },
        {
            "kind": "deduction",
            "code": "PF_EE",
            "label": "Provident fund",
            "employees": 3,
            "amount": "5400.00",
        },
        {
            "kind": "employer",
            "code": "ESI_ER",
            "label": "Employer ESI",
            "employees": 1,
            "amount": "975.00",
        },
    ]
