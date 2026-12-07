"""Phase 6: aggregate rebate."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.loader import load_contract, load_history, read_json
from quote_engine.models import Contract, HistoryEntry
from quote_engine.rebate import compute_rebates
from quote_engine.resolver import resolve

FIX = Path(__file__).parent / "fixtures"
D = Decimal


@pytest.fixture(scope="module")
def contract() -> Contract:
    return load_contract(FIX / "contract.json")


@pytest.fixture(scope="module")
def history():
    return load_history(FIX / "order_history.json")


def spend(d: str, value: str, item="HRC-2.5") -> HistoryEntry:
    return HistoryEntry(
        order_id=f"S-{d}-{value}",
        date=date.fromisoformat(d),
        item=item,
        qty=D(1),
        net_value=D(value),
    )


def test_crossing_with_this_order(contract, history):
    lines = [("HRC-2.5", D("26101320.00")), ("CUB-50", D("3295880.00"))]
    [r] = compute_rebates(resolve(contract, date(2026, 11, 18)), history, lines)
    assert r.source == "MSA + Amendment 2"
    assert r.threshold == D(90000000)
    assert r.prior_spend == D("69262100.00")
    assert r.cumulative == D("98659300.00")
    assert r.reached and r.triggered_by_order and not r.already_triggered
    assert r.rebate_total == r.rebate_from_order == D("1233241.25")
    assert r.conditions.startswith("Conditional on no undisputed invoice")


def test_below_threshold(contract, history):
    lines = [("HRC-2.5", D("23604672.00")), ("CUB-50", D("3175305.00"))]
    [r] = compute_rebates(resolve(contract, date(2026, 6, 10)), history, lines)
    assert r.prior_spend == D("38308020.00")
    assert r.cumulative == D("65087997.00")
    assert not r.reached
    assert r.gap == D("34912003.00")
    assert r.rebate_if_reached == D("1000000.00")
    assert r.rebate_total == 0


def test_already_triggered(contract):
    hist = [spend("2026-02-01", "95000000")]
    [r] = compute_rebates(resolve(contract, date(2026, 11, 18)), hist, [("CUB-50", D("1000000"))])
    assert r.already_triggered and not r.triggered_by_order
    assert r.rebate_total == D("1200000.00")  # 96,000,000 * 1.25%
    assert r.rebate_from_order == D("12500.00")


def test_previous_year_not_counted(contract):
    hist = [spend("2025-12-31", "95000000")]
    [r] = compute_rebates(resolve(contract, date(2026, 11, 18)), hist, [("CUB-50", D("1"))])
    assert r.prior_spend == 0 and not r.reached


def non_retro_contract() -> Contract:
    data = read_json(FIX / "contract.json")
    data["base"]["clauses"]["9.1"]["retroactive"] = False
    return Contract.model_validate(data)


def test_non_retroactive_crossing():
    c = non_retro_contract()
    hist = [spend("2026-02-01", "85000000")]
    [r] = compute_rebates(resolve(c, date(2026, 11, 18)), hist, [("HRC-2.5", D("10000000"))])
    # excess = 95m - 90m = 5m; 1.25% = 62,500
    assert r.rebate_total == D("62500.00")
    assert r.rebate_from_order == D("62500.00")


def test_non_retroactive_already_triggered():
    c = non_retro_contract()
    hist = [spend("2026-02-01", "92000000")]
    [r] = compute_rebates(resolve(c, date(2026, 11, 18)), hist, [("HRC-2.5", D("1000000"))])
    assert r.rebate_total == D("37500.00")  # 3m excess
    assert r.rebate_from_order == D("12500.00")  # min(1m, 3m)


def test_non_retroactive_below():
    c = non_retro_contract()
    [r] = compute_rebates(resolve(c, date(2026, 11, 18)), [], [("HRC-2.5", D("1"))])
    assert r.rebate_if_reached == 0 and "non-retroactive" in r.note


def test_applies_to_filters_items():
    data = read_json(FIX / "contract.json")
    data["base"]["clauses"]["9.1"]["applies_to"] = ["CUB-50"]
    c = Contract.model_validate(data)
    hist = [spend("2026-02-01", "1000"), spend("2026-02-02", "500", item="CUB-50")]
    lines = [("HRC-2.5", D("100")), ("CUB-50", D("50"))]
    [r] = compute_rebates(resolve(c, date(2026, 11, 18)), hist, lines)
    assert (r.prior_spend, r.order_net) == (D("500"), D("50"))


def test_missing_retroactive_is_error():
    data = read_json(FIX / "contract.json")
    del data["base"]["clauses"]["9.1"]["retroactive"]
    with pytest.raises(Exception, match="retroactive"):
        Contract.model_validate(data)
