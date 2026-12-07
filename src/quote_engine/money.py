"""Decimal helpers for money and percentages.

The only rounding rule in the system lives here: ROUND_HALF_UP to 2 decimals.
"""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)


def money(value: Decimal | int | str) -> Decimal:
    """Round a value to 2 decimals using ROUND_HALF_UP."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def pct(percent: Decimal) -> Decimal:
    """Convert a percent-unit value (3.5 means 3.5%) to a fraction (0.035)."""
    return percent / HUNDRED


def keep_factor(percent: Decimal) -> Decimal:
    """Multiplier left after a percentage discount: ``1 - percent/100``."""
    return ONE - pct(percent)


def fmt(value: Decimal) -> str:
    """Format money with thousands separators and 2 decimals: 64400 -> '64,400.00'."""
    return f"{money(value):,.2f}"


def plain(value: Decimal) -> str:
    """Format money with 2 decimals and no separators (for JSON): 64400 -> '64400.00'."""
    return f"{money(value):.2f}"
