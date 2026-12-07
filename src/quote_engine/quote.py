"""Orchestration: build a full quote (or a what-if table) as result objects.

Calculation code never prints; :mod:`quote_engine.report` renders these objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from quote_engine.alerts import Alert, renewal_alerts
from quote_engine.discounts import (
    DiscountCandidate,
    Opportunity,
    PaymentTerm,
    line_discounts,
    net_unit_price,
    paid_early,
    payment_terms,
)
from quote_engine.loader import require_consistent
from quote_engine.models import Contract, DataError, HistoryEntry, IndexData, Order
from quote_engine.money import ZERO, money
from quote_engine.pricing import PriceResult, price_item
from quote_engine.rebate import RebateResult, compute_rebates
from quote_engine.resolver import ResolvedTerms, resolve

M = {"money": True}
DEFAULT_EXPIRY_WARNING_DAYS = 30


@dataclass
class LineResult:
    item: str
    name: str
    unit: str
    qty: Decimal
    price: PriceResult
    discounts: list[DiscountCandidate]
    payment_terms: list[PaymentTerm]
    unit_net: Decimal = field(metadata=M)
    line_gross: Decimal = field(metadata=M)
    line_net: Decimal = field(metadata=M)
    line_paid_early: Decimal = field(metadata=M)


@dataclass
class OrderTotals:
    gross: Decimal = field(metadata=M)
    net: Decimal = field(metadata=M)
    saving: Decimal = field(metadata=M)
    paid_early: Decimal = field(metadata=M)
    payment_clause_ids: list[str] = field(default_factory=list)


@dataclass
class QuoteResult:
    contract_id: str
    buyer: str
    supplier: str
    currency: str
    order_date: date
    documents_in_force: list[str]
    lines: list[LineResult]
    totals: OrderTotals
    rebates: list[RebateResult]
    alerts: list[Alert]
    opportunities: list[Opportunity]
    expiry_warning_days: int


def _price_line(
    terms: ResolvedTerms,
    contract: Contract,
    index: IndexData,
    history: list[HistoryEntry],
    item: str,
    qty: Decimal,
    expiry_warning_days: int,
    price: PriceResult | None = None,
) -> tuple[LineResult, list[Opportunity]]:
    price = price or price_item(terms, item, index)
    found = line_discounts(terms, item, qty, history, expiry_warning_days)
    unit_net = net_unit_price(price.unit_price, found.candidates)
    line_net = money(unit_net * qty)
    payments = payment_terms(terms, item)
    line = LineResult(
        item=item,
        name=contract.items[item].name,
        unit=contract.items[item].unit,
        qty=qty,
        price=price,
        discounts=found.candidates,
        payment_terms=payments,
        unit_net=unit_net,
        line_gross=money(price.unit_price * qty),
        line_net=line_net,
        line_paid_early=paid_early(line_net, payments),
    )
    return line, found.opportunities


def build_quote(
    contract: Contract,
    index: IndexData,
    history: list[HistoryEntry],
    order: Order,
    on_date: date | None = None,
    expiry_warning_days: int = DEFAULT_EXPIRY_WARNING_DAYS,
) -> QuoteResult:
    """Price every order line on ``on_date`` (default: the order date)."""
    require_consistent(contract, history, order)
    on = on_date or order.date
    terms = resolve(contract, on)

    lines: list[LineResult] = []
    opportunities: list[Opportunity] = []
    for order_line in order.lines:
        line, opps = _price_line(
            terms, contract, index, history, order_line.item, order_line.qty, expiry_warning_days
        )
        lines.append(line)
        opportunities.extend(opps)

    payment_ids: list[str] = []
    for line in lines:
        for p in line.payment_terms:
            if p.clause_id not in payment_ids:
                payment_ids.append(p.clause_id)
    gross = sum((ln.line_gross for ln in lines), ZERO)
    net = sum((ln.line_net for ln in lines), ZERO)
    totals = OrderTotals(
        gross=gross,
        net=net,
        saving=gross - net,
        paid_early=sum((ln.line_paid_early for ln in lines), ZERO),
        payment_clause_ids=payment_ids,
    )
    rebates = compute_rebates(terms, history, [(ln.item, ln.line_net) for ln in lines])
    return QuoteResult(
        contract_id=contract.id,
        buyer=contract.buyer,
        supplier=contract.supplier,
        currency=contract.currency,
        order_date=on,
        documents_in_force=list(terms.documents_in_force),
        lines=lines,
        totals=totals,
        rebates=rebates,
        alerts=renewal_alerts(terms),
        opportunities=opportunities,
        expiry_warning_days=expiry_warning_days,
    )


# --------------------------------------------------------------------------- what-if


@dataclass
class WhatIfRow:
    qty: Decimal
    winning: list[DiscountCandidate]
    label: str
    unit_net: Decimal = field(metadata=M)
    line_total: Decimal = field(metadata=M)
    lowest: bool = False


@dataclass
class WhatIfResult:
    contract_id: str
    currency: str
    order_date: date
    item: str
    name: str
    unit: str
    price: PriceResult
    rows: list[WhatIfRow]


def winning_label(candidates: list[DiscountCandidate]) -> str:
    """Short label for applied discounts, e.g. '3.5% volume' or '3.0% festive promotion'."""
    parts = [
        f"{c.discount_pct}% {'volume' if c.kind == 'volume' else c.title.lower()}"
        for c in candidates
        if c.applied
    ]
    return " + ".join(parts) or "none"


def what_if(
    contract: Contract,
    index: IndexData,
    history: list[HistoryEntry],
    item: str,
    quantities: list[Decimal],
    on_date: date,
    expiry_warning_days: int = DEFAULT_EXPIRY_WARNING_DAYS,
) -> WhatIfResult:
    """Price one line of ``item`` at each quantity (no rebate)."""
    if item not in contract.items:
        raise DataError(f"what-if item '{item}' is not in contract items")
    require_consistent(contract, history)
    terms = resolve(contract, on_date)
    price = price_item(terms, item, index)
    rows = []
    for qty in quantities:
        line, _ = _price_line(
            terms, contract, index, history, item, qty, expiry_warning_days, price=price
        )
        winners = [c for c in line.discounts if c.applied]
        rows.append(
            WhatIfRow(
                qty=qty,
                winning=winners,
                label=winning_label(line.discounts),
                unit_net=line.unit_net,
                line_total=line.line_net,
            )
        )
    if rows:
        best = min(r.unit_net for r in rows)
        for r in rows:
            r.lowest = r.unit_net == best
    return WhatIfResult(
        contract_id=contract.id,
        currency=contract.currency,
        order_date=on_date,
        item=item,
        name=contract.items[item].name,
        unit=contract.items[item].unit,
        price=price,
        rows=rows,
    )
