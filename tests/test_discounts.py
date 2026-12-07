"""Phase 5: volume tiers, promotions, stacking and early payment."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.discounts import (
    DiscountCandidate,
    apply_stacking,
    line_discounts,
    net_unit_price,
    paid_early,
    payment_terms,
)
from quote_engine.loader import load_contract, load_history, read_json
from quote_engine.models import Contract, HistoryEntry, Period
from quote_engine.periods import window
from quote_engine.resolver import resolve

FIX = Path(__file__).parent / "fixtures"
D = Decimal


@pytest.fixture(scope="module")
def contract() -> Contract:
    return load_contract(FIX / "contract.json")


@pytest.fixture(scope="module")
def history():
    return load_history(FIX / "order_history.json")


def h(d: str, item: str, qty: int) -> HistoryEntry:
    return HistoryEntry(
        order_id=f"X-{d}-{item}", date=date.fromisoformat(d), item=item, qty=D(qty), net_value=D(0)
    )


def disc(contract, on, item, qty, history, warn=30):
    return line_discounts(resolve(contract, on), item, D(qty), history, warn)


# --- windows ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("period", "on", "start", "end"),
    [
        (Period.CALENDAR_MONTH, date(2026, 2, 14), date(2026, 2, 1), date(2026, 2, 28)),
        (Period.CALENDAR_MONTH, date(2026, 12, 31), date(2026, 12, 1), date(2026, 12, 31)),
        (Period.CALENDAR_QUARTER, date(2026, 11, 18), date(2026, 10, 1), date(2026, 12, 31)),
        (Period.CALENDAR_QUARTER, date(2026, 4, 1), date(2026, 4, 1), date(2026, 6, 30)),
        (Period.CALENDAR_QUARTER, date(2026, 3, 31), date(2026, 1, 1), date(2026, 3, 31)),
        (Period.CALENDAR_YEAR, date(2026, 6, 10), date(2026, 1, 1), date(2026, 12, 31)),
    ],
)
def test_windows(period, on, start, end):
    assert window(period, on) == (start, end)


# --- volume ----------------------------------------------------------------


def test_volume_quarter(contract, history):
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 420, history)
    vol = r.candidates[0]
    assert (vol.clause_id, vol.discount_pct, vol.applied) == ("8.1", D("3.5"), True)
    assert vol.why == ["200 already ordered 2026-10-01 to 2026-12-31 + 420 now = 620 (tier 600+)"]
    nxt = [o for o in r.opportunities if o.kind == "next_tier"][0]
    assert (nxt.qty_needed, nxt.deadline, nxt.discount_pct) == (
        D(380),
        date(2026, 12, 31),
        D("5.0"),
    )


def test_volume_month(contract, history):
    r = disc(contract, date(2026, 11, 18), "CUB-50", 3500, history)
    vol = r.candidates[0]
    assert vol.discount_pct == D("3.0")
    assert vol.why == [
        "2000 already ordered 2026-11-01 to 2026-11-30 + 3500 now = 5500 (tier 4000+)"
    ]
    assert r.opportunities == []  # top tier


def test_volume_year_window():
    data = read_json(FIX / "contract.json")
    data["base"]["clauses"]["8.2"]["period"] = "calendar_year"
    c = Contract.model_validate(data)
    hist = [h("2025-12-31", "CUB-50", 9000), h("2026-01-02", "CUB-50", 1000)]
    r = disc(c, date(2026, 3, 10), "CUB-50", 500, hist)
    assert r.candidates == []  # 1000 + 500 < 2000; last year's order not counted
    assert r.opportunities[0].qty_needed == 500


def test_other_items_ignored(contract):
    hist = [h("2026-11-02", "HRC-2.5", 5000)]
    r = disc(contract, date(2026, 11, 18), "CUB-50", 1000, hist)
    assert r.candidates == []
    assert r.opportunities[0].qty_needed == 500


def test_same_day_boundaries(contract):
    hist = [
        h("2026-10-01", "HRC-2.5", 100),  # window start: counted
        h("2026-11-18", "HRC-2.5", 100),  # same day as order: counted
        h("2026-11-19", "HRC-2.5", 1000),  # after the order: not counted
        h("2026-09-30", "HRC-2.5", 1000),  # previous quarter: not counted
    ]
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 100, hist)
    assert r.candidates[0].discount_pct == D("2.0")  # 300 total
    assert r.candidates[0].why[0].startswith("200 already ordered")


def test_no_tier_reached(contract):
    r = disc(contract, date(2026, 11, 18), "CUB-50", 100, [])
    assert r.candidates == []
    assert r.opportunities[0].qty_needed == 1400


# --- promotion -------------------------------------------------------------


def test_promo_dates_inclusive(contract):
    for on in (date(2026, 10, 15), date(2026, 12, 10)):
        r = disc(contract, on, "HRC-2.5", 300, [])
        assert any(c.clause_id == "8.5" for c in r.candidates), on
    r = disc(contract, date(2026, 12, 11), "HRC-2.5", 300, [])
    assert not any(c.clause_id == "8.5" for c in r.candidates)


def test_promo_below_minimum(contract):
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 200, [])
    assert not any(c.clause_id == "8.5" for c in r.candidates)
    opp = [o for o in r.opportunities if o.kind == "promo_minimum"][0]
    assert opp.qty_needed == 100


def test_promo_expiring_window(contract):
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 300, [], warn=30)
    exp = [o for o in r.opportunities if o.kind == "promo_expiring"][0]
    assert (exp.deadline, exp.days_left) == (date(2026, 12, 10), 22)
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 300, [], warn=21)
    assert not any(o.kind == "promo_expiring" for o in r.opportunities)


# --- stacking --------------------------------------------------------------


def test_stacking_best_wins(contract, history):
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 420, history)
    promo = [c for c in r.candidates if c.clause_id == "8.5"][0]
    assert not promo.applied
    assert promo.superseded_by == "Steel coil volume discount (clause 8.1)"
    assert promo.why == [
        "order of 420 meets the 300 minimum; valid until 2026-12-10 (22 days left)"
    ]
    r = disc(contract, date(2026, 11, 18), "HRC-2.5", 300, history)  # 500 -> 2.0% vs promo 3.0%
    applied = [c.clause_id for c in r.candidates if c.applied]
    assert applied == ["8.5"]


def _cand(cid, pct, group):
    return DiscountCandidate(cid, f"T{cid}", "volume", D(pct), "MSA", [], group)


def test_stacking_tie_break_lowest_id():
    cands = apply_stacking([_cand("8.9", "3", "g"), _cand("8.10", "3", "g"), _cand("9", "1", None)])
    applied = {c.clause_id for c in cands if c.applied}
    assert applied == {"8.10", "9"}  # string order: "8.10" < "8.9"


def test_no_group_all_apply():
    cands = apply_stacking([_cand("1", "2", None), _cand("2", "3", None)])
    assert all(c.applied for c in cands)
    assert net_unit_price(D("100.00"), cands) == D("95.06")  # 100 * .98 * .97


def test_net_rounded_once():
    assert net_unit_price(D("970.80"), [_cand("8.2", "3.0", "v")]) == D("941.68")


# --- early payment ---------------------------------------------------------


def test_early_payment(contract):
    terms = resolve(contract, date(2026, 11, 18))
    pays = payment_terms(terms, "HRC-2.5")
    assert [p.clause_id for p in pays] == ["10.2"]
    assert paid_early(D("26101320.00"), pays) == D("25709800.20")
    assert paid_early(D("3175305.00"), pays) == D("3127675.43")  # .425 rounds up
    assert paid_early(D("100.00"), []) == D("100.00")
