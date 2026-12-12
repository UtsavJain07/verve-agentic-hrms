"""Exact money: the engine's decimal context, rounding by a rule, and amounts by slabs.

The engine never touches a float. Its public functions run under `ENGINE_CONTEXT`, which traps
`FloatOperation`, so a float that slips in (`Decimal(0.1)`, or a comparison with a float) raises
at once instead of rounding quietly. Amounts stay exact until a rule of the rules file rounds
them; nothing else rounds.

This module knows nothing of the rules file's schema, so the schema can use it too.
"""

import functools
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    FloatOperation,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Final, Literal, Protocol

ZERO: Final = Decimal(0)
ONE: Final = Decimal(1)
CENT: Final = Decimal("0.01")
NO_MONEY: Final = Decimal("0.00")
ENGINE_CONTEXT: Final = Context(
    prec=28,
    rounding=ROUND_HALF_EVEN,
    traps=[FloatOperation, InvalidOperation, DivisionByZero, Overflow],
)
# The modes a rules file may round by. "up" and "down" mean towards the larger and the smaller
# amount, as "rounded up to the next rupee" does.
ROUNDING_MODES: Final = {
    "half_up": ROUND_HALF_UP,
    "half_even": ROUND_HALF_EVEN,
    "up": ROUND_CEILING,
    "down": ROUND_FLOOR,
}
# The steps a rules file may round to: the paisa, the rupee and ten rupees.
ROUNDING_STEPS: Final = (Decimal("0.01"), Decimal(1), Decimal(10))


# Set while an engine function runs under ENGINE_CONTEXT, so the calls it makes skip re-entering it.
_UNDER_CONTEXT: Final = ContextVar("payroll_engine_exact", default=False)


def exact[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Run `function` under the engine's decimal context, which refuses floats.

    A call from inside another engine function is already under it and runs as it is.
    """

    @functools.wraps(function)
    def under_context(*args: P.args, **kwargs: P.kwargs) -> R:
        if _UNDER_CONTEXT.get():
            return function(*args, **kwargs)
        token = _UNDER_CONTEXT.set(True)
        try:
            with localcontext(ENGINE_CONTEXT):
                return function(*args, **kwargs)
        finally:
            _UNDER_CONTEXT.reset(token)

    return under_context


@exact
def round_to(amount: Decimal, step: Decimal, mode: str) -> Decimal:
    """Round `amount` to a multiple of `step` by `mode`, as money with two places.

    Args:
        amount: The exact amount.
        step: One of `ROUNDING_STEPS`.
        mode: One of `ROUNDING_MODES`.

    Returns:
        The rounded amount, such as `Decimal("1800.00")`.
    """
    units = (amount / step).to_integral_value(rounding=ROUNDING_MODES[mode])
    return (units * step).quantize(CENT)


def two_places(amount: Decimal) -> Decimal:
    """Return `amount` with two decimal places when that loses nothing, else unchanged.

    Products of rates and amounts carry trailing zeros (`198894.0000`); this tidies them for
    reading without rounding anything.
    """
    cents = amount.quantize(CENT)
    return cents if cents == amount else amount


def decimal_text(value: Decimal) -> str:
    """Return `value` as plain decimal text, never in exponent form, for JSON."""
    return format(value, "f")


class Band(Protocol):
    """A band of amounts from `from_` to `to` (`None`: no end).

    Which end holds an amount on the boundary depends on how a statute words its bands: "exceeds
    X but does not exceed Y" puts it in the lower band (the band holds its `to`), "X and above"
    in the upper one (the band holds its `from_`). The first band holds 0 either way.
    """

    @property
    def from_(self) -> Decimal:
        """Where the band starts: the top of the band before."""
        ...

    @property
    def to(self) -> Decimal | None:
        """Where the band ends, or `None` for the last."""
        ...


class Slab(Band, Protocol):
    """A band of income taxed at one rate."""

    @property
    def rate(self) -> Decimal:
        """The rate on the part of the income inside the band."""
        ...


def band_for[B: Band](
    amount: Decimal, bands: Sequence[B], *, includes: Literal["from", "to"] = "to"
) -> B:
    """Return the band `amount` falls in.

    Args:
        amount: The amount, 0 or more.
        bands: Validated bands: they start at 0, leave no gap and end open.
        includes: Which end of a band holds an amount on the boundary: `to` (the band before
            the boundary) or `from` (the band after it).

    Raises:
        ValueError: If there are no bands, or the last one has an end below `amount`.
    """
    for band in bands:
        if band.to is None or amount < band.to or (includes == "to" and amount == band.to):
            return band
    raise ValueError(f"No band holds {amount}.")


@exact
def tax_on_slabs(income: Decimal, slabs: Sequence[Slab]) -> Decimal:
    """Return the tax on `income` by marginal slabs: each rate on the part inside its slab."""
    tax = ZERO
    for slab in slabs:
        if income <= slab.from_:
            break
        top = income if slab.to is None else min(income, slab.to)
        tax += slab.rate * (top - slab.from_)
    return tax
