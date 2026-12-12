"""Exact money: rounding by a rule, tidy decimals, bands and marginal slabs, and no floats."""

import decimal
from decimal import Decimal, FloatOperation
from pathlib import Path
from typing import Final

import pytest

from verve.modules.payroll.engine.money import (
    ENGINE_CONTEXT,
    band_for,
    decimal_text,
    exact,
    round_to,
    tax_on_slabs,
    two_places,
)
from verve.modules.payroll.rules import read_rules_file

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
# 0-5,00,000 at 0; up to 10,00,000 at 10%; up to 20,00,000 at 20%; above at 25% (made up).
SLABS: Final = RULES.income_tax.slabs


@pytest.mark.parametrize(
    ("amount", "step", "mode", "rounded"),
    [
        ("10.005", "0.01", "half_up", "10.01"),
        ("10.005", "0.01", "half_even", "10.00"),
        ("10.015", "0.01", "half_even", "10.02"),
        ("10.001", "0.01", "up", "10.01"),
        ("10.009", "0.01", "down", "10.00"),
        ("2.5", "1", "half_up", "3.00"),
        ("2.5", "1", "half_even", "2.00"),
        ("3.5", "1", "half_even", "4.00"),
        ("2.01", "1", "up", "3.00"),
        ("2.00", "1", "up", "2.00"),
        ("2.99", "1", "down", "2.00"),
        ("1234", "10", "half_up", "1230.00"),
        ("1235", "10", "half_up", "1240.00"),
        ("1239.99", "10", "down", "1230.00"),
        ("1230.01", "10", "up", "1240.00"),
        ("-2.5", "1", "half_up", "-3.00"),
        ("-2.01", "1", "up", "-2.00"),
        ("-2.01", "1", "down", "-3.00"),
    ],
)
def test_round_to_rounds_to_a_step_by_a_mode(
    amount: str, step: str, mode: str, rounded: str
) -> None:
    result = round_to(Decimal(amount), Decimal(step), mode)

    assert result == Decimal(rounded)
    assert result.as_tuple().exponent == -2


def test_two_places_tidies_trailing_zeros_without_rounding() -> None:
    assert str(two_places(Decimal("198894.0000"))) == "198894.00"
    assert str(two_places(Decimal(5))) == "5.00"
    assert str(two_places(Decimal("1.005"))) == "1.005"


@pytest.mark.parametrize(
    ("value", "text"),
    [(Decimal("1E+3"), "1000"), (Decimal("0.10"), "0.10"), (Decimal("-0.5"), "-0.5")],
)
def test_decimal_text_never_uses_an_exponent(value: Decimal, text: str) -> None:
    assert decimal_text(value) == text


@pytest.mark.parametrize(
    ("amount", "index"),
    [("0", 0), ("500000", 0), ("500000.01", 1), ("1000000", 1), ("2000000.01", 3), ("1E+9", 3)],
)
def test_a_band_holds_amounts_above_its_start_up_to_and_including_its_top(
    amount: str, index: int
) -> None:
    assert band_for(Decimal(amount), SLABS) is SLABS[index]


@pytest.mark.parametrize(
    ("amount", "index"),
    [("0", 0), ("499999.99", 0), ("500000", 1), ("1000000", 2), ("2000000", 3)],
)
def test_bands_that_hold_their_start_put_a_boundary_amount_in_the_upper_band(
    amount: str, index: int
) -> None:
    assert band_for(Decimal(amount), SLABS, includes="from") is SLABS[index]


def test_there_is_no_band_to_find_in_no_bands_or_past_a_closed_last_band() -> None:
    with pytest.raises(ValueError, match="No band holds 1"):
        band_for(Decimal(1), ())
    with pytest.raises(ValueError, match=r"No band holds 1000000\.01"):
        band_for(Decimal("1000000.01"), SLABS[:2])


@pytest.mark.parametrize(
    ("income", "tax"),
    [
        ("0", "0"),
        ("500000", "0"),
        ("750000", "25000"),
        ("1000000", "50000"),
        ("1500000", "150000"),
        ("2500000", "375000"),
    ],
)
def test_tax_on_slabs_taxes_each_part_at_its_own_rate(income: str, tax: str) -> None:
    # 7,50,000: 10% of 2,50,000. 15,00,000: 50,000 + 20% of 5,00,000.
    # 25,00,000: 50,000 + 2,00,000 + 25% of 5,00,000.
    assert tax_on_slabs(Decimal(income), SLABS) == Decimal(tax)


def test_the_engine_context_refuses_floats() -> None:
    @exact
    def compare(value: float) -> bool:
        return Decimal(1) < value

    @exact
    def convert(value: float) -> Decimal:
        return Decimal(value)

    with pytest.raises(FloatOperation):
        compare(1.5)
    with pytest.raises(FloatOperation):
        convert(0.1)


def traps_floats() -> bool:
    return bool(decimal.getcontext().traps[FloatOperation])


def test_the_engine_context_holds_for_nested_calls_and_is_left_after_them() -> None:
    inner = exact(traps_floats)

    @exact
    def outer() -> bool:
        return inner()

    before = traps_floats()

    assert outer() is True
    assert traps_floats() == before


def test_the_engine_context_is_left_when_a_call_raises() -> None:
    @exact
    def fails() -> None:
        raise ValueError("stop")

    before = traps_floats()

    with pytest.raises(ValueError, match="stop"):
        fails()
    assert traps_floats() == before
    assert exact(traps_floats)() is True


def test_the_engine_context_traps_what_must_never_pass_quietly() -> None:
    traps = ENGINE_CONTEXT.traps

    assert ENGINE_CONTEXT.prec == 28
    assert traps[FloatOperation]
    assert traps[decimal.InvalidOperation]
    assert traps[decimal.DivisionByZero]
    assert traps[decimal.Overflow]
