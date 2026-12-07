"""Phase 7: golden scenarios from BUILD_INSTRUCTIONS section 9 and Appendix B."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.loader import load_contract, load_history, load_index, load_order
from quote_engine.quote import build_quote, what_if
from quote_engine.report import render_json, render_text, render_what_if_text

FIX = Path(__file__).parent / "fixtures"
D = Decimal

APPENDIX_B = """\
MSA-HPE-KMA-2026-007 | Kaveri Metals & Alloys Ltd. | order dated 2026-11-18
Terms in force: MSA, Amendment 1, Amendment 2, Amendment 3

=== HRC-2.5  Hot-Rolled Steel Coil 2.5 mm  x 420 tonnes ===
Price      INR 64,400.00/tonne  [Steel coil price formula, clause 7.1; MSA + Amendment 2]
           HBI 116 (2026-09) vs base 100: raw 64,960.00, held to 15% collar at 64,400.00
Discount   -3.5%: Steel coil volume discount [clause 8.1; MSA]
           200 already ordered 2026-10-01 to 2026-12-31 + 420 now = 620 (tier 600+)
Discount   not applied: Festive promotion [clause 8.5; Amendment 3]
           order of 420 meets the 300 minimum; valid until 2026-12-10 (22 days left)
           superseded by Steel coil volume discount (clause 8.1), not stackable
Net        INR 62,146.00/tonne  ->  line total INR 26,101,320.00  (gross 27,048,000.00)

=== CUB-50  Electrolytic Copper Busbar 50x6  x 3500 kgs ===
Price      INR 970.80/kg  [Copper busbar price formula, clause 7.2; MSA + Amendment 1]
           LME_CU_USD_T 10600 x USDINR 88.0 / 1000 + premium 38 (2026-10)
Discount   -3.0%: Copper busbar volume discount [clause 8.2; MSA + Amendment 1]
           2000 already ordered 2026-11-01 to 2026-11-30 + 3500 now = 5500 (tier 4000+)
Net        INR 941.68/kg  ->  line total INR 3,295,880.00  (gross 3,397,800.00)

=== ORDER TOTAL ===
Gross at formula prices   INR 30,445,800.00
Net after discounts       INR 29,397,200.00   (saving 1,048,600.00)
If paid within terms*     INR 28,956,242.00   (*early-payment discount, clause 10.2)

=== ANNUAL AGGREGATE REBATE [clause 9.1; MSA + Amendment 2] ===
Threshold INR 90,000,000.00 on net purchases of all products, rebate 1.25% of ALL net purchases in the year
Net purchases so far 69,262,100.00 + this order 29,397,200.00 = 98,659,300.00
THIS ORDER REACHES THE THRESHOLD. Rebate on the full year's purchases: INR 1,233,241.25
(Without this order, purchases of 69,262,100.00 were 20,737,900.00 short.)
Check: Conditional on no undisputed invoice overdue by more than 30 days at year end (Clause 9.3). Settled by credit note within 60 days after year end.

=== FOR REVIEW ===
  ! Clause 2.2: the 90-day non-renewal notice deadline was 2026-10-02 (47 days ago). The contract will auto-renew for 12 months from 2027-01-01 on the terms then in force, unless the parties agree otherwise.
  - HRC-2.5: order 380 more tonnes by 2026-12-31 to reach the 5.0% tier (1000+) [clause 8.1]
  - HRC-2.5: Festive promotion (3.0%) expires 2026-12-10, in 22 days [clause 8.5]

Flagged items are for human review; confirm against the signed documents before ordering.
"""  # noqa: E501


def normalise(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.strip().splitlines()]


@pytest.fixture(scope="module")
def inputs():
    return (
        load_contract(FIX / "contract.json"),
        load_index(FIX / "index_series.json"),
        load_history(FIX / "order_history.json"),
        load_order(FIX / "order.json"),
    )


@pytest.fixture(scope="module")
def main_quote(inputs):
    return build_quote(*inputs)


@pytest.fixture(scope="module")
def june_quote(inputs):
    return build_quote(*inputs, on_date=date(2026, 6, 10))


# --- 9.1 main scenario -----------------------------------------------------


def test_main_documents(main_quote):
    assert main_quote.documents_in_force == ["MSA", "Amendment 1", "Amendment 2", "Amendment 3"]


def test_main_steel_line(main_quote):
    hrc = main_quote.lines[0]
    assert hrc.price.raw_price == D("64960.00")
    assert hrc.price.unit_price == D("64400.00")
    assert hrc.price.source == "MSA + Amendment 2"
    assert hrc.price.reference_month == "2026-09"
    vol, promo = hrc.discounts
    assert (vol.clause_id, vol.discount_pct, vol.applied) == ("8.1", D("3.5"), True)
    assert (promo.clause_id, promo.discount_pct, promo.applied) == ("8.5", D("3.0"), False)
    assert hrc.unit_net == D("62146.00")
    assert hrc.line_net == D("26101320.00")
    assert hrc.line_gross == D("27048000.00")


def test_main_copper_line(main_quote):
    cub = main_quote.lines[1]
    assert cub.price.unit_price == D("970.80")
    assert cub.price.reference_month == "2026-10"
    assert cub.price.source == "MSA + Amendment 1"
    assert [(d.discount_pct, d.applied) for d in cub.discounts] == [(D("3.0"), True)]
    assert cub.unit_net == D("941.68")
    assert cub.line_net == D("3295880.00")
    assert cub.line_gross == D("3397800.00")


def test_main_totals(main_quote):
    t = main_quote.totals
    assert t.gross == D("30445800.00")
    assert t.net == D("29397200.00")
    assert t.saving == D("1048600.00")
    assert t.paid_early == D("28956242.00")


def test_main_rebate(main_quote):
    [r] = main_quote.rebates
    assert r.source == "MSA + Amendment 2"
    assert r.threshold == D("90000000")
    assert r.rebate_pct == D("1.25") and r.retroactive
    assert r.prior_spend == D("69262100.00")
    assert r.cumulative == D("98659300.00")
    assert r.triggered_by_order and not r.already_triggered
    assert r.rebate_total == r.rebate_from_order == D("1233241.25")
    assert "Clause 9.3" in r.conditions


def test_main_alerts_and_opportunities(main_quote):
    [a] = main_quote.alerts
    assert (a.deadline, a.days, a.renews_from, a.renew_months) == (
        date(2026, 10, 2),
        47,
        date(2027, 1, 1),
        12,
    )
    opps = main_quote.opportunities
    assert [(o.item, o.kind, o.clause_id) for o in opps] == [
        ("HRC-2.5", "next_tier", "8.1"),
        ("HRC-2.5", "promo_expiring", "8.5"),
    ]
    assert opps[0].qty_needed == 380 and opps[0].deadline == date(2026, 12, 31)
    assert opps[1].deadline == date(2026, 12, 10) and opps[1].days_left == 22


def test_main_text_report_matches_appendix_b(main_quote):
    assert normalise(render_text(main_quote)) == normalise(APPENDIX_B)


def test_main_json(main_quote):
    data = json.loads(render_json(main_quote))
    assert data["order_date"] == "2026-11-18"
    assert data["totals"]["net"] == "29397200.00"
    assert data["totals"]["paid_early"] == "28956242.00"
    line = data["lines"][0]
    assert line["unit_net"] == "62146.00"
    assert line["price"]["unit_price"] == "64400.00"
    assert line["discounts"][0]["discount_pct"] == "3.5"
    assert line["qty"] == "420"
    assert data["rebates"][0]["rebate_total"] == "1233241.25"
    assert data["rebates"][0]["threshold"] == "90000000.00"


# --- 9.2 earlier date ------------------------------------------------------


def test_june_scenario(june_quote):
    q = june_quote
    assert q.documents_in_force == ["MSA", "Amendment 1"]
    hrc, cub = q.lines
    assert hrc.price.unit_price == D("58240.00") and not hrc.price.collar_applied
    assert hrc.price.reference_month == "2026-03"
    assert [(d.discount_pct, d.applied) for d in hrc.discounts] == [(D("3.5"), True)]
    assert "350 already ordered 2026-04-01 to 2026-06-30 + 420 now = 770" in hrc.discounts[0].why[0]
    assert hrc.unit_net == D("56201.60")
    assert hrc.line_net == D("23604672.00")
    assert hrc.line_gross == D("24460800.00")

    assert cub.price.unit_price == D("921.05") and cub.price.reference_month == "2026-05"
    assert cub.discounts[0].discount_pct == D("1.5")
    assert cub.discounts[0].why[0].startswith("0 already ordered")
    assert cub.unit_net == D("907.23")
    assert cub.line_net == D("3175305.00")
    assert cub.line_gross == D("3223675.00")

    assert q.totals.gross == D("27684475.00")
    assert q.totals.net == D("26779977.00")
    assert q.totals.paid_early == D("26378277.35")

    [r] = q.rebates
    assert r.source == "MSA"
    assert r.threshold == D("100000000")
    assert r.prior_spend == D("38308020.00")
    assert r.cumulative == D("65087997.00")
    assert not r.reached
    assert r.gap == D("34912003.00")
    assert r.rebate_if_reached == D("1000000.00")

    [a] = q.alerts
    assert a.deadline == date(2026, 10, 2) and a.days == 114 and a.kind == "notice_upcoming"
    assert all(d.clause_id != "8.5" for ln in q.lines for d in ln.discounts)
    assert all(o.clause_id != "8.5" for o in q.opportunities)


def test_june_text(june_quote):
    text = render_text(june_quote)
    assert "Terms in force: MSA, Amendment 1\n" in text
    assert "within 20% collar" in text
    assert "34,912,003.00" in text
    assert "114 days left" in text
    assert "Festive" not in text


# --- 9.3 what-if -----------------------------------------------------------


def test_what_if_table(inputs):
    contract, index, history, _ = inputs
    qtys = [D(q) for q in (200, 300, 400, 420, 600, 780)]
    w = what_if(contract, index, history, "HRC-2.5", qtys, date(2026, 11, 18))
    got = [(r.qty, r.label, r.unit_net, r.line_total, r.lowest) for r in w.rows]
    assert got == [
        (D(200), "2.0% volume", D("63112.00"), D("12622400.00"), False),
        (D(300), "3.0% festive promotion", D("62468.00"), D("18740400.00"), False),
        (D(400), "3.5% volume", D("62146.00"), D("24858400.00"), True),
        (D(420), "3.5% volume", D("62146.00"), D("26101320.00"), True),
        (D(600), "3.5% volume", D("62146.00"), D("37287600.00"), True),
        (D(780), "3.5% volume", D("62146.00"), D("48473880.00"), True),
    ]
    text = render_what_if_text(w)
    assert text.count("<- lowest per-unit") == 4
    assert "12,622,400.00" in text
