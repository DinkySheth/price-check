"""Phase 4: reference months and formula prices."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.loader import load_contract, load_index, read_json
from quote_engine.models import Contract, PricingError
from quote_engine.pricing import price_item, reference_month
from quote_engine.resolver import resolve

FIX = Path(__file__).parent / "fixtures"
QUARTERLY = [1, 4, 7, 10]
MONTHLY = list(range(1, 13))


@pytest.fixture(scope="module")
def contract() -> Contract:
    return load_contract(FIX / "contract.json")


@pytest.fixture(scope="module")
def index():
    return load_index(FIX / "index_series.json")


@pytest.mark.parametrize(
    ("order_date", "months", "lag", "expected"),
    [
        (date(2026, 11, 18), QUARTERLY, 1, "2026-09"),
        (date(2026, 3, 10), QUARTERLY, 1, "2025-12"),
        (date(2026, 11, 5), MONTHLY, 1, "2026-10"),
        (date(2026, 1, 20), MONTHLY, 1, "2025-12"),
        (date(2026, 4, 1), QUARTERLY, 0, "2026-04"),
        (date(2026, 2, 1), [6], 2, "2025-04"),
        (date(2026, 1, 1), [1], 13, "2024-12"),
    ],
)
def test_reference_month(order_date, months, lag, expected):
    assert reference_month(order_date, months, lag) == expected


def test_collar_upper_bound(contract, index):
    p = price_item(resolve(contract, date(2026, 11, 18)), "HRC-2.5", index)
    assert p.reference_month == "2026-09"
    assert p.raw_price == Decimal("64960.00")
    assert p.unit_price == Decimal("64400.00")
    assert p.collar_applied
    assert p.source == "MSA + Amendment 2"
    assert p.note == "HBI 116 (2026-09) vs base 100: raw 64,960.00, held to 15% collar at 64,400.00"


def test_collar_not_binding(contract, index):
    p = price_item(resolve(contract, date(2026, 6, 10)), "HRC-2.5", index)
    assert p.reference_month == "2026-03"
    assert p.unit_price == Decimal("58240.00")
    assert not p.collar_applied


def test_collar_lower_bound(contract):
    idx = {"HBI": {"2026-09": Decimal(70)}}
    p = price_item(resolve(contract, date(2026, 11, 18)), "HRC-2.5", idx)
    assert p.raw_price == Decimal("39200.00")
    assert p.unit_price == Decimal("47600.00")  # 56000 * 0.85
    assert p.collar_applied


def test_collar_absent():
    data = read_json(FIX / "contract.json")
    del data["base"]["clauses"]["7.1"]["collar_pct"]
    data["amendments"][1]["changes"].pop("7.1")
    c = Contract.model_validate(data)
    p = price_item(resolve(c, date(2026, 11, 18)), "HRC-2.5", {"HBI": {"2026-09": Decimal(150)}})
    assert p.unit_price == Decimal("84000.00")
    assert not p.collar_applied
    assert p.collar_pct is None


def test_fx_formula(contract, index):
    p = price_item(resolve(contract, date(2026, 11, 18)), "CUB-50", index)
    assert p.reference_month == "2026-10"
    assert p.unit_price == Decimal("970.80")
    assert p.source == "MSA + Amendment 1"
    assert p.note == "LME_CU_USD_T 10600 x USDINR 88.0 / 1000 + premium 38 (2026-10)"
    p = price_item(resolve(contract, date(2026, 6, 10)), "CUB-50", index)
    assert p.unit_price == Decimal("921.05")


def test_fx_rounding_half_up(contract):
    idx = {"LME_CU_USD_T": {"2026-10": Decimal("1")}, "USDINR": {"2026-10": Decimal("5")}}
    # 1 * 5 / 1000 + 38 = 38.005 -> 38.01 (half up)
    p = price_item(resolve(contract, date(2026, 11, 18)), "CUB-50", idx)
    assert p.unit_price == Decimal("38.01")


def test_missing_series_value(contract, index):
    with pytest.raises(PricingError, match="'HBI' has no value for 2026-09"):
        price_item(resolve(contract, date(2026, 11, 18)), "HRC-2.5", {"HBI": {}})


def test_missing_series(contract):
    with pytest.raises(PricingError, match=r"'USDINR' is not in the index file.*clause 7\.2"):
        price_item(
            resolve(contract, date(2026, 11, 18)),
            "CUB-50",
            {"LME_CU_USD_T": {"2026-10": Decimal(1)}},
        )


def test_no_price_clause():
    data = read_json(FIX / "contract.json")
    data["amendments"].append(
        {"id": "Amendment 4", "effective": "2026-11-01", "changes": {"7.2": {"terminated": True}}}
    )
    c = Contract.model_validate(data)
    with pytest.raises(PricingError, match="no price clause is in force for item 'CUB-50'"):
        price_item(resolve(c, date(2026, 11, 18)), "CUB-50", {})
