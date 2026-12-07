"""Per-line discounts: volume tiers, promotions, stacking and early payment (section 4.5)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from quote_engine.models import (
    HistoryEntry,
    PaymentDiscount,
    TimeLimitedDiscount,
    VolumeDiscount,
)
from quote_engine.money import ONE, ZERO, keep_factor, money
from quote_engine.periods import window
from quote_engine.resolver import ResolvedClause, ResolvedTerms

VOLUME = "volume"
PROMOTION = "promotion"


@dataclass
class DiscountCandidate:
    clause_id: str
    title: str
    kind: str  # "volume" | "promotion"
    discount_pct: Decimal
    source: str
    why: list[str]
    stack_group: str | None
    applied: bool = True
    superseded_by: str | None = None


@dataclass
class Opportunity:
    item: str
    clause_id: str
    kind: str  # "next_tier" | "promo_minimum" | "promo_expiring"
    title: str
    discount_pct: Decimal
    qty_needed: Decimal | None = None
    tier_min_qty: Decimal | None = None
    deadline: date | None = None
    days_left: int | None = None


@dataclass
class PaymentTerm:
    clause_id: str
    title: str
    source: str
    discount_pct: Decimal
    pay_within_days: int


@dataclass
class LineDiscounts:
    candidates: list[DiscountCandidate]
    opportunities: list[Opportunity]


def prior_quantity(history: list[HistoryEntry], item: str, start: date, end: date) -> Decimal:
    """Sum of history qty for ``item`` dated within ``[start, end]`` (inclusive)."""
    return sum((h.qty for h in history if h.item == item and start <= h.date <= end), ZERO)


def _volume(
    rc: ResolvedClause, item: str, qty: Decimal, on: date, history: list[HistoryEntry]
) -> tuple[DiscountCandidate | None, Opportunity | None]:
    c: VolumeDiscount = rc.clause
    start, end = window(c.period, on)
    prior = prior_quantity(history, item, start, on)
    cumulative = prior + qty
    reached = [t for t in c.tiers if t.min_qty <= cumulative]
    above = [t for t in c.tiers if t.min_qty > cumulative]

    opportunity = None
    if above:
        nxt = above[0]
        opportunity = Opportunity(
            item=item,
            clause_id=rc.id,
            kind="next_tier",
            title=c.title,
            discount_pct=nxt.discount_pct,
            qty_needed=nxt.min_qty - cumulative,
            tier_min_qty=nxt.min_qty,
            deadline=end,
            days_left=(end - on).days,
        )
    if not reached:
        return None, opportunity
    tier = reached[-1]
    why = (
        f"{prior} already ordered {start} to {end} + {qty} now = {cumulative} "
        f"(tier {tier.min_qty}+)"
    )
    candidate = DiscountCandidate(
        clause_id=rc.id,
        title=c.title,
        kind=VOLUME,
        discount_pct=tier.discount_pct,
        source=rc.source,
        why=[why],
        stack_group=c.stack_group,
    )
    return candidate, opportunity


def _promotion(
    rc: ResolvedClause, item: str, qty: Decimal, on: date, expiry_warning_days: int
) -> tuple[DiscountCandidate | None, list[Opportunity]]:
    c: TimeLimitedDiscount = rc.clause
    if not (c.valid_from <= on <= c.valid_to):
        return None, []
    days_left = (c.valid_to - on).days
    if qty < c.min_order_qty:
        return None, [
            Opportunity(
                item=item,
                clause_id=rc.id,
                kind="promo_minimum",
                title=c.title,
                discount_pct=c.discount_pct,
                qty_needed=c.min_order_qty - qty,
                tier_min_qty=c.min_order_qty,
                deadline=c.valid_to,
                days_left=days_left,
            )
        ]
    validity = f"valid until {c.valid_to} ({days_left} days left)"
    if c.min_order_qty > 0:
        why = f"order of {qty} meets the {c.min_order_qty} minimum; {validity}"
    else:
        why = validity
    candidate = DiscountCandidate(
        clause_id=rc.id,
        title=c.title,
        kind=PROMOTION,
        discount_pct=c.discount_pct,
        source=rc.source,
        why=[why],
        stack_group=c.stack_group,
    )
    opportunities = []
    if days_left <= expiry_warning_days:
        opportunities.append(
            Opportunity(
                item=item,
                clause_id=rc.id,
                kind="promo_expiring",
                title=c.title,
                discount_pct=c.discount_pct,
                deadline=c.valid_to,
                days_left=days_left,
            )
        )
    return candidate, opportunities


def apply_stacking(candidates: list[DiscountCandidate]) -> list[DiscountCandidate]:
    """Within each stack group only the highest percent applies (ties: lowest clause id)."""
    groups: dict[str, list[DiscountCandidate]] = {}
    for cand in candidates:
        cand.applied, cand.superseded_by = True, None
        if cand.stack_group is not None:
            groups.setdefault(cand.stack_group, []).append(cand)
    for members in groups.values():
        winner = min(members, key=lambda m: (-m.discount_pct, m.clause_id))
        for m in members:
            if m is not winner:
                m.applied = False
                m.superseded_by = f"{winner.title} (clause {winner.clause_id})"
    return candidates


def line_discounts(
    terms: ResolvedTerms,
    item: str,
    qty: Decimal,
    history: list[HistoryEntry],
    expiry_warning_days: int,
) -> LineDiscounts:
    """All discount candidates (with stacking applied) and opportunities for one line."""
    on = terms.on_date
    candidates: list[DiscountCandidate] = []
    opportunities: list[Opportunity] = []
    for rc in terms.for_item(item, VolumeDiscount, TimeLimitedDiscount):
        if isinstance(rc.clause, VolumeDiscount):
            cand, opp = _volume(rc, item, qty, on, history)
            opps = [opp] if opp else []
        else:
            cand, opps = _promotion(rc, item, qty, on, expiry_warning_days)
        if cand:
            candidates.append(cand)
        opportunities.extend(opps)
    return LineDiscounts(apply_stacking(candidates), opportunities)


def net_unit_price(price: Decimal, candidates: list[DiscountCandidate]) -> Decimal:
    """``price * prod(1 - pct/100)`` over applied candidates, rounded once to 2 decimals."""
    factor = ONE
    for cand in candidates:
        if cand.applied:
            factor *= keep_factor(cand.discount_pct)
    return money(price * factor)


def payment_terms(terms: ResolvedTerms, item: str) -> list[PaymentTerm]:
    return [
        PaymentTerm(
            clause_id=rc.id,
            title=rc.clause.title,
            source=rc.source,
            discount_pct=rc.clause.discount_pct,
            pay_within_days=rc.clause.pay_within_days,
        )
        for rc in terms.for_item(item, PaymentDiscount)
    ]


def paid_early(line_net: Decimal, payments: list[PaymentTerm]) -> Decimal:
    """Line value if paid within the early-payment terms (rounded to 2 decimals)."""
    factor = ONE
    for p in payments:
        factor *= keep_factor(p.discount_pct)
    return money(line_net * factor)
