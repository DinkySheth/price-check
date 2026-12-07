"""Formula prices: reference month, index formula, FX formula and collar."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from quote_engine.models import FormulaPrice, FxFormulaPrice, IndexData, PricingError
from quote_engine.money import HUNDRED, ONE, fmt, money
from quote_engine.periods import month_key, shift_month
from quote_engine.resolver import ResolvedTerms


def reference_month(order_date: date, adjust_months: list[int], lag_months: int) -> str:
    """Month key whose index values set the price on ``order_date``.

    1. Latest adjust month <= order month in the order's year, else the largest adjust
       month of the previous year.
    2. Subtract ``lag_months`` (wrapping across years).
    """
    earlier = [m for m in adjust_months if m <= order_date.month]
    if earlier:
        year, month = order_date.year, max(earlier)
    else:
        year, month = order_date.year - 1, max(adjust_months)
    year, month = shift_month(year, month, -lag_months)
    return month_key(year, month)


def lookup(index: IndexData, series: str, month: str, clause_id: str, item: str) -> Decimal:
    if series not in index:
        raise PricingError(
            f"index series '{series}' is not in the index file "
            f"(needed by clause {clause_id} to price {item})"
        )
    try:
        return index[series][month]
    except KeyError:
        raise PricingError(
            f"index series '{series}' has no value for {month} "
            f"(needed by clause {clause_id} to price {item})"
        ) from None


@dataclass
class PriceResult:
    item: str
    clause_id: str
    title: str
    source: str
    clause_type: str
    reference_month: str
    unit_price: Decimal = field(metadata={"money": True})
    raw_price: Decimal = field(metadata={"money": True})
    collar_applied: bool
    collar_pct: Decimal | None
    inputs: dict[str, Decimal]
    note: str


def price_item(terms: ResolvedTerms, item: str, index: IndexData) -> PriceResult:
    """Price one unit of ``item`` on ``terms.on_date``."""
    clauses = terms.for_item(item, FormulaPrice, FxFormulaPrice)
    if not clauses:
        raise PricingError(
            f"no price clause is in force for item '{item}' on {terms.on_date} "
            f"(documents in force: {', '.join(terms.documents_in_force)})"
        )
    if len(clauses) > 1:
        ids = ", ".join(rc.id for rc in clauses)
        raise PricingError(f"item '{item}' has more than one price clause in force: {ids}")
    rc = clauses[0]
    c = rc.clause
    ref = reference_month(terms.on_date, c.adjust_months, c.lag_months)

    if isinstance(c, FormulaPrice):
        idx = lookup(index, c.index_series, ref, rc.id, item)
        raw = c.base_price * idx / c.base_index
        price = raw
        collar_applied = False
        note = f"{c.index_series} {idx} ({ref}) vs base {c.base_index}: raw {fmt(raw)}"
        if c.collar_pct is not None:
            lo = c.base_price * (ONE - c.collar_pct / HUNDRED)
            hi = c.base_price * (ONE + c.collar_pct / HUNDRED)
            price = min(max(raw, lo), hi)
            collar_applied = price != raw
            if collar_applied:
                note += f", held to {c.collar_pct}% collar at {fmt(price)}"
            else:
                note += f", within {c.collar_pct}% collar"
        inputs = {"index_value": idx, "base_index": c.base_index, "base_price": c.base_price}
        return PriceResult(
            item=item,
            clause_id=rc.id,
            title=c.title,
            source=rc.source,
            clause_type=c.type,
            reference_month=ref,
            unit_price=money(price),
            raw_price=money(raw),
            collar_applied=collar_applied,
            collar_pct=c.collar_pct,
            inputs=inputs,
            note=note,
        )

    commodity = lookup(index, c.commodity_series, ref, rc.id, item)
    fx = lookup(index, c.fx_series, ref, rc.id, item)
    raw = commodity * fx / c.divisor + c.premium_per_unit
    note = (
        f"{c.commodity_series} {commodity} x {c.fx_series} {fx} / {c.divisor} "
        f"+ premium {c.premium_per_unit} ({ref})"
    )
    return PriceResult(
        item=item,
        clause_id=rc.id,
        title=c.title,
        source=rc.source,
        clause_type=c.type,
        reference_month=ref,
        unit_price=money(raw),
        raw_price=money(raw),
        collar_applied=False,
        collar_pct=None,
        inputs={
            "commodity_value": commodity,
            "fx_value": fx,
            "divisor": c.divisor,
            "premium_per_unit": c.premium_per_unit,
        },
        note=note,
    )
