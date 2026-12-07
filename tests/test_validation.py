"""Phase 2: models and loader."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.loader import (
    cross_check,
    load_contract,
    load_history,
    load_index,
    load_order,
    read_json,
)
from quote_engine.models import Contract, DataError, FormulaPrice

FIX = Path(__file__).parent / "fixtures"


def raw_contract() -> dict:
    return read_json(FIX / "contract.json")


def write(tmp_path: Path, name: str, data) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data, default=str), encoding="utf-8")
    return path


def test_fixtures_load():
    contract = load_contract(FIX / "contract.json")
    index = load_index(FIX / "index_series.json")
    history = load_history(FIX / "order_history.json")
    order = load_order(FIX / "order.json")
    assert contract.id == "MSA-HPE-KMA-2026-007"
    assert isinstance(contract.base.clauses["7.1"], FormulaPrice)
    assert index["USDINR"]["2026-10"] == Decimal("88.0")
    assert isinstance(index["USDINR"]["2026-10"], Decimal)
    assert history[1].net_value == Decimal("2651700.00")
    assert order.lines[0].qty == Decimal(420)
    assert cross_check(contract, history, order) == []


def test_floats_become_decimal():
    data = read_json(FIX / "index_series.json")
    assert isinstance(data["USDINR"]["2026-01"], Decimal)


def test_missing_file(tmp_path):
    with pytest.raises(DataError, match="file not found"):
        load_contract(tmp_path / "nope.json")


def test_invalid_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(DataError, match=r"bad\.json: invalid JSON at line 1"):
        load_contract(path)


def test_missing_field(tmp_path):
    data = raw_contract()
    del data["base"]["clauses"]["7.1"]["base_price"]
    with pytest.raises(DataError) as exc:
        load_contract(write(tmp_path, "c.json", data))
    assert "base.clauses.7.1.formula_price.base_price: Field required" in str(exc.value)


def test_unknown_clause_type(tmp_path):
    data = raw_contract()
    data["base"]["clauses"]["7.1"]["type"] = "magic_price"
    with pytest.raises(DataError) as exc:
        load_contract(write(tmp_path, "c.json", data))
    assert "base.clauses.7.1" in str(exc.value)
    assert "magic_price" in str(exc.value)


def test_unknown_field_rejected(tmp_path):
    data = raw_contract()
    data["base"]["clauses"]["7.1"]["colar_pct"] = 10
    with pytest.raises(DataError, match="colar_pct"):
        load_contract(write(tmp_path, "c.json", data))


def test_applies_to_unknown_item(tmp_path):
    data = raw_contract()
    data["base"]["clauses"]["8.1"]["applies_to"] = ["HRC-9.9"]
    with pytest.raises(DataError, match=r"MSA clause 8\.1: applies_to item 'HRC-9\.9'"):
        load_contract(write(tmp_path, "c.json", data))


def test_amendment_applies_to_unknown_item(tmp_path):
    data = raw_contract()
    data["amendments"][2]["changes"]["8.5"]["applies_to"] = ["XYZ"]
    with pytest.raises(DataError, match=r"Amendment 3 clause 8\.5: applies_to item 'XYZ'"):
        load_contract(write(tmp_path, "c.json", data))


def test_amendment_before_base(tmp_path):
    data = raw_contract()
    data["amendments"][0]["effective"] = "2025-12-01"
    with pytest.raises(DataError, match="Amendment 1: effective date 2025-12-01 is before"):
        load_contract(write(tmp_path, "c.json", data))


def test_negative_qty(tmp_path):
    path = write(tmp_path, "o.json", {"date": "2026-11-18", "lines": [{"item": "X", "qty": -5}]})
    with pytest.raises(DataError, match=r"lines\.0\.qty: Input should be greater than 0"):
        load_order(path)


def test_zero_qty_history(tmp_path):
    rows = [{"order_id": "A", "date": "2026-01-01", "item": "X", "qty": 0, "net_value": 1}]
    with pytest.raises(DataError, match=r"0\.qty"):
        load_history(write(tmp_path, "h.json", rows))


def test_bad_date(tmp_path):
    path = write(tmp_path, "o.json", {"date": "2026-13-45", "lines": [{"item": "X", "qty": 1}]})
    with pytest.raises(DataError, match=r"o\.json.*\n.*date"):
        load_order(path)


def test_bad_month_key(tmp_path):
    with pytest.raises(DataError, match="HBI.2026-13"):
        load_index(write(tmp_path, "i.json", {"HBI": {"2026-13": 100}}))


def test_duplicate_order_id(tmp_path):
    row = {"order_id": "A", "date": "2026-01-01", "item": "X", "qty": 1, "net_value": 1}
    with pytest.raises(DataError, match="'A' appears more than once"):
        load_history(write(tmp_path, "h.json", [row, row]))


def test_float_rejected_by_model():
    data = raw_contract()
    data["base"]["clauses"]["7.1"]["base_price"] = 56000.5  # a real binary float
    with pytest.raises(Exception, match="floating-point"):
        Contract.model_validate(data)


def test_unsorted_tiers(tmp_path):
    data = raw_contract()
    data["base"]["clauses"]["8.1"]["tiers"].reverse()
    with pytest.raises(DataError, match="ascending"):
        load_contract(write(tmp_path, "c.json", data))


def test_termination_must_be_exact(tmp_path):
    data = raw_contract()
    data["amendments"][0]["changes"]["8.2"] = {"terminated": True, "title": "x"}
    with pytest.raises(DataError, match="termination must be exactly"):
        load_contract(write(tmp_path, "c.json", data))


SRC = Path(__file__).parent.parent / "src"


def _source_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.py"))


def test_no_float_in_src():
    text = _source_text()
    assert "float(" not in text
    assert "parse_float=Decimal" in text


@pytest.mark.parametrize(
    "needle", ["56000", "90000000", "100000000", "HBI", "USDINR", "HRC-2.5", "CUB-50", "MSA-HPE"]
)
def test_no_contract_values_in_src(needle):
    assert needle not in _source_text()


def test_cross_check_unknown_items():
    contract = load_contract(FIX / "contract.json")
    order = load_order(FIX / "order.json").model_copy(
        update={"lines": [load_order(FIX / "order.json").lines[0].model_copy(update={"item": "Q"})]}
    )
    assert cross_check(contract, None, order) == ["order line 1: item 'Q' is not in contract items"]
