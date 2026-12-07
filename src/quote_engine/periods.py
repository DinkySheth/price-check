"""Calendar windows (month / quarter / year) and month arithmetic."""

from datetime import date, timedelta

from quote_engine.models import Period


def month_key(year: int, month: int) -> str:
    """Return a ``YYYY-MM`` key."""
    return f"{year:04d}-{month:02d}"


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """Move (year, month) by ``delta`` months, wrapping across years."""
    total = year * 12 + (month - 1) + delta
    new_year, zero_based = divmod(total, 12)
    return new_year, zero_based + 1


def _month_end(year: int, month: int) -> date:
    next_year, next_month = shift_month(year, month, 1)
    return date(next_year, next_month, 1) - timedelta(days=1)


def window(period: Period, on: date) -> tuple[date, date]:
    """Return the inclusive (start, end) of the calendar period containing ``on``."""
    if period == Period.CALENDAR_MONTH:
        return date(on.year, on.month, 1), _month_end(on.year, on.month)
    if period == Period.CALENDAR_QUARTER:
        first = 3 * ((on.month - 1) // 3) + 1
        return date(on.year, first, 1), _month_end(on.year, first + 2)
    if period == Period.CALENDAR_YEAR:
        return date(on.year, 1, 1), date(on.year, 12, 31)
    raise ValueError(f"unsupported period: {period!r}")


PERIOD_NOUN = {
    Period.CALENDAR_MONTH: "month",
    Period.CALENDAR_QUARTER: "quarter",
    Period.CALENDAR_YEAR: "year",
}
