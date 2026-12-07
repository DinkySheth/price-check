"""Aggregate rebate on combined spend across products (section 4.6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from quote_engine.models import AggregateRebate, HistoryEntry
from quote_engine.money import ZERO, money, pct
from quote_engine.periods import window
from quote_engine.resolver import ResolvedTerms

M = {"money": True}


@dataclass
class RebateResult:
    clause_id: str
    title: str
    source: str
    period: str
    window_start: date
    window_end: date
    applies_to: str | list[str]
    rebate_pct: Decimal
    retroactive: bool
    conditions: str | None
    threshold: Decimal = field(metadata=M)
    prior_spend: Decimal = field(metadata=M)
    order_net: Decimal = field(metadata=M)
    cumulative: Decimal = field(metadata=M)
    reached: bool = False
    already_triggered: bool = False
    triggered_by_order: bool = False
    rebate_total: Decimal = field(default=ZERO, metadata=M)
    rebate_from_order: Decimal = field(default=ZERO, metadata=M)
    gap: Decimal = field(default=ZERO, metadata=M)
    rebate_if_reached: Decimal = field(default=ZERO, metadata=M)
    note: str | None = None


def compute_rebates(
    terms: ResolvedTerms,
    history: list[HistoryEntry],
    line_nets: list[tuple[str, Decimal]],
) -> list[RebateResult]:
    """Evaluate every aggregate_rebate clause in force.

    ``line_nets`` is ``[(item, line_net), ...]`` for the current order.
    """
    on = terms.on_date
    results = []
    for rc in terms.of_type(AggregateRebate):
        c: AggregateRebate = rc.clause
        start, end = window(c.period, on)
        prior = sum(
            (h.net_value for h in history if c.applies(h.item) and start <= h.date <= on), ZERO
        )
        order_net = sum((net for item, net in line_nets if c.applies(item)), ZERO)
        cumulative = prior + order_net
        rate = pct(c.rebate_pct)
        r = RebateResult(
            clause_id=rc.id,
            title=c.title,
            source=rc.source,
            period=c.period.value,
            window_start=start,
            window_end=end,
            applies_to=c.applies_to,
            rebate_pct=c.rebate_pct,
            retroactive=c.retroactive,
            conditions=c.conditions,
            threshold=c.threshold_value,
            prior_spend=prior,
            order_net=order_net,
            cumulative=cumulative,
        )
        threshold = c.threshold_value
        if cumulative >= threshold:
            r.reached = True
            r.already_triggered = prior >= threshold
            r.triggered_by_order = not r.already_triggered
            if c.retroactive:
                r.rebate_total = money(cumulative * rate)
                r.rebate_from_order = (
                    money(order_net * rate) if r.already_triggered else r.rebate_total
                )
            else:
                excess = cumulative - threshold
                r.rebate_total = money(excess * rate)
                r.rebate_from_order = money(min(order_net, excess) * rate)
        else:
            r.gap = threshold - cumulative
            if c.retroactive:
                r.rebate_if_reached = money(threshold * rate)
            else:
                r.note = "non-retroactive: the rebate applies only to spend above the threshold"
        results.append(r)
    return results
