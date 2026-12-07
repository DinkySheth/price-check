"""Render result objects as a text report or JSON.

Wording rule: findings are "flagged" and "for review"; nothing here asserts an
overcharge or a guaranteed saving.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any

from quote_engine.alerts import NOTICE_PASSED, Alert
from quote_engine.discounts import Opportunity
from quote_engine.models import Period
from quote_engine.money import fmt, plain
from quote_engine.periods import PERIOD_NOUN
from quote_engine.quote import LineResult, QuoteResult, WhatIfResult
from quote_engine.rebate import RebateResult
from quote_engine.resolver import ResolvedTerms

LABEL = 11  # width of the left label column ("Price      ")
INDENT = " " * LABEL
CLOSING = (
    "Flagged items are for human review; confirm against the signed documents before ordering."
)


def _days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def _units(unit: str, qty: Decimal) -> str:
    return unit if qty == 1 else f"{unit}s"


# --------------------------------------------------------------------------- text


def _line_block(line: LineResult, cur: str) -> list[str]:
    p = line.price
    out = [
        f"=== {line.item}  {line.name}  x {line.qty} {_units(line.unit, line.qty)} ===",
        f"{'Price':<{LABEL}}{cur} {fmt(p.unit_price)}/{line.unit}  "
        f"[{p.title}, clause {p.clause_id}; {p.source}]",
        f"{INDENT}{p.note}",
    ]
    if not line.discounts:
        out.append(f"{'Discount':<{LABEL}}none in force for this line")
    for d in line.discounts:
        ref = f"[clause {d.clause_id}; {d.source}]"
        if d.applied:
            out.append(f"{'Discount':<{LABEL}}-{d.discount_pct}%: {d.title} {ref}")
        else:
            out.append(f"{'Discount':<{LABEL}}not applied: {d.title} {ref}")
        out.extend(f"{INDENT}{w}" for w in d.why)
        if d.superseded_by:
            out.append(f"{INDENT}superseded by {d.superseded_by}, not stackable")
    out.append(
        f"{'Net':<{LABEL}}{cur} {fmt(line.unit_net)}/{line.unit}  ->  "
        f"line total {cur} {fmt(line.line_net)}  (gross {fmt(line.line_gross)})"
    )
    return out


def _rebate_block(r: RebateResult, cur: str) -> list[str]:
    noun = PERIOD_NOUN[Period(r.period)]
    scope = "all products" if r.applies_to == "all" else ", ".join(r.applies_to)
    basis = (
        f"ALL net purchases in the {noun}" if r.retroactive else "net purchases above the threshold"
    )
    out = [
        f"=== {r.title.upper()} [clause {r.clause_id}; {r.source}] ===",
        f"Threshold {cur} {fmt(r.threshold)} on net purchases of {scope}, "
        f"rebate {r.rebate_pct}% of {basis}",
        f"Net purchases so far {fmt(r.prior_spend)} + this order {fmt(r.order_net)} "
        f"= {fmt(r.cumulative)}",
    ]
    if r.triggered_by_order:
        what = f"the full {noun}'s purchases" if r.retroactive else "purchases above the threshold"
        out.append(
            f"THIS ORDER REACHES THE THRESHOLD. Rebate on {what}: {cur} {fmt(r.rebate_total)}"
        )
        out.append(
            f"(Without this order, purchases of {fmt(r.prior_spend)} were "
            f"{fmt(r.threshold - r.prior_spend)} short.)"
        )
    elif r.already_triggered:
        out.append(
            f"Threshold already reached before this order. Rebate attributable to this order: "
            f"{cur} {fmt(r.rebate_from_order)} ({noun} total so far {cur} {fmt(r.rebate_total)})"
        )
    else:
        out.append(
            f"Threshold not reached: {cur} {fmt(r.gap)} more net purchases needed "
            f"by {r.window_end}."
        )
        if r.retroactive:
            out.append(f"If reached, the rebate would be about {cur} {fmt(r.rebate_if_reached)}.")
        elif r.note:
            out.append(f"Note: {r.note}.")
    if r.conditions:
        out.append(f"Check: {r.conditions}")
    return out


def _alert_line(a: Alert) -> str:
    if a.kind == NOTICE_PASSED:
        return (
            f"  ! Clause {a.clause_id}: the {a.notice_days}-day non-renewal notice deadline was "
            f"{a.deadline} ({_days(a.days)} ago). The contract will auto-renew for "
            f"{a.renew_months} months from {a.renews_from} on the terms then in force, "
            f"unless the parties agree otherwise."
        )
    return (
        f"  ! Clause {a.clause_id}: the {a.notice_days}-day non-renewal notice is due by "
        f"{a.deadline} ({_days(a.days)} left). Without notice the contract auto-renews for "
        f"{a.renew_months} months from {a.renews_from}."
    )


def _opportunity_line(o: Opportunity, units: dict[str, str]) -> str:
    unit = units.get(o.item, "unit")
    if o.kind == "next_tier":
        return (
            f"  - {o.item}: order {o.qty_needed} more {_units(unit, o.qty_needed)} by "
            f"{o.deadline} to reach the {o.discount_pct}% tier ({o.tier_min_qty}+) "
            f"[clause {o.clause_id}]"
        )
    if o.kind == "promo_minimum":
        return (
            f"  - {o.item}: order {o.qty_needed} more {_units(unit, o.qty_needed)} on this PO "
            f"to qualify for {o.title} ({o.discount_pct}%, valid until {o.deadline}) "
            f"[clause {o.clause_id}]"
        )
    return (
        f"  - {o.item}: {o.title} ({o.discount_pct}%) expires {o.deadline}, "
        f"in {_days(o.days_left or 0)} [clause {o.clause_id}]"
    )


def render_text(q: QuoteResult) -> str:
    cur = q.currency
    out = [
        f"{q.contract_id} | {q.supplier} | order dated {q.order_date}",
        f"Terms in force: {', '.join(q.documents_in_force)}",
        "",
    ]
    for line in q.lines:
        out += _line_block(line, cur) + [""]

    t = q.totals
    out += [
        "=== ORDER TOTAL ===",
        f"{'Gross at formula prices':<26}{cur} {fmt(t.gross)}",
        f"{'Net after discounts':<26}{cur} {fmt(t.net)}   (saving {fmt(t.saving)})",
    ]
    if t.payment_clause_ids:
        word = "clause" if len(t.payment_clause_ids) == 1 else "clauses"
        out.append(
            f"{'If paid within terms*':<26}{cur} {fmt(t.paid_early)}   "
            f"(*early-payment discount, {word} {', '.join(t.payment_clause_ids)})"
        )
    out.append("")

    for r in q.rebates:
        out += _rebate_block(r, cur) + [""]

    units = {ln.item: ln.unit for ln in q.lines}
    out.append("=== FOR REVIEW ===")
    review = [_alert_line(a) for a in q.alerts]
    review += [_opportunity_line(o, units) for o in q.opportunities]
    out += review or ["  (nothing flagged)"]
    out += ["", CLOSING]
    return "\n".join(out) + "\n"


def render_what_if_text(w: WhatIfResult) -> str:
    cur = w.currency
    p = w.price
    head_net = f"net/{w.unit}"
    out = [
        f"What-if: {w.item}  {w.name} on {w.order_date} (one line only, no rebate)",
        f"Price {cur} {fmt(p.unit_price)}/{w.unit}  [{p.title}, clause {p.clause_id}; {p.source}]",
        "",
        f"{'qty':>10}  {'winning discount':<28}{head_net:>14}{'line total':>18}",
    ]
    for r in w.rows:
        mark = "  <- lowest per-unit" if r.lowest else ""
        out.append(
            f"{r.qty!s:>10}  {r.label:<28}{fmt(r.unit_net):>14}{fmt(r.line_total):>18}{mark}"
        )
    out += ["", CLOSING]
    return "\n".join(out) + "\n"


def _value_text(value: Any) -> str:
    if isinstance(value, list):
        if value and hasattr(value[0], "min_qty"):
            return ", ".join(f"{t.min_qty}+: {t.discount_pct}%" for t in value)
        return ", ".join(str(v) for v in value)
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def render_terms_text(terms: ResolvedTerms) -> str:
    c = terms.contract
    out = [
        f"{c.id} | {c.supplier} | terms in force on {terms.on_date}",
        f"Documents in force: {', '.join(terms.documents_in_force)}",
        "",
    ]
    for rc in terms.clauses.values():
        model = rc.clause
        out.append(f"Clause {rc.id}  {model.title}  ({model.type})  [{rc.source}]")
        for name in type(model).model_fields:
            if name in ("type", "title"):
                continue
            value = getattr(model, name)
            if value is None:
                continue
            origin = rc.provenance.get(name)
            origin_text = f"from {origin}" if origin else "default"
            out.append(f"    {name:<18} {_value_text(value):<40} [{origin_text}]")
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------- JSON


def to_jsonable(obj: Any, money_field: bool = False) -> Any:
    """Convert result objects to JSON-ready data.

    Money -> string with 2 decimals; other Decimals (percent, qty) -> plain string;
    dates -> ISO strings.
    """
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {
            f.name: to_jsonable(getattr(obj, f.name), bool(f.metadata.get("money")))
            for f in dataclasses.fields(obj)
        }
    if isinstance(obj, Decimal):
        return plain(obj) if money_field else str(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v, money_field) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(v, money_field) for v in obj]
    return obj


def render_json(result: Any) -> str:
    return json.dumps(to_jsonable(result), indent=2) + "\n"
