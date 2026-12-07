"""Phase 3: amendment resolution and provenance."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from quote_engine.loader import load_contract, read_json
from quote_engine.models import Contract, ResolutionError, TimeLimitedDiscount
from quote_engine.resolver import resolve

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def contract() -> Contract:
    return load_contract(FIX / "contract.json")


def contract_with(amendments: list[dict]) -> Contract:
    data = read_json(FIX / "contract.json")
    data["amendments"].extend(amendments)
    return Contract.model_validate(data)


def test_terms_2026_03_10(contract):
    t = resolve(contract, date(2026, 3, 10))
    assert t.documents_in_force == ["MSA"]
    assert t.clauses["7.2"].clause.premium_per_unit == 42
    assert t.clauses["8.2"].clause.tiers[0].min_qty == 2000
    assert t.clauses["7.1"].clause.collar_pct == 20
    assert "8.5" not in t.clauses
    assert t.clauses["7.2"].source == "MSA"


def test_terms_2026_06_10(contract):
    t = resolve(contract, date(2026, 6, 10))
    assert t.documents_in_force == ["MSA", "Amendment 1"]
    assert t.clauses["7.2"].clause.premium_per_unit == 38
    assert t.clauses["7.2"].provenance["premium_per_unit"] == "Amendment 1"
    assert t.clauses["7.2"].provenance["divisor"] == "MSA"
    assert t.clauses["7.1"].clause.collar_pct == 20
    assert t.clauses["7.1"].provenance["collar_pct"] == "MSA"
    assert t.clauses["9.1"].clause.threshold_value == 100000000


def test_amendment_effective_day_inclusive(contract):
    assert resolve(contract, date(2026, 6, 30)).clauses["7.1"].clause.collar_pct == 20
    t = resolve(contract, date(2026, 7, 1))
    assert t.documents_in_force == ["MSA", "Amendment 1", "Amendment 2"]
    assert t.clauses["7.1"].clause.collar_pct == 15
    assert t.clauses["9.1"].clause.rebate_pct == Decimal("1.25")


def test_terms_2026_11_18(contract):
    t = resolve(contract, date(2026, 11, 18))
    assert t.documents_in_force == ["MSA", "Amendment 1", "Amendment 2", "Amendment 3"]
    assert isinstance(t.clauses["8.5"].clause, TimeLimitedDiscount)
    assert t.clauses["8.5"].clause.min_order_qty == 300


def test_provenance_strings(contract):
    t = resolve(contract, date(2026, 11, 18))
    assert t.clauses["7.1"].source == "MSA + Amendment 2"
    assert t.clauses["7.2"].source == "MSA + Amendment 1"
    assert t.clauses["8.1"].source == "MSA"
    assert t.clauses["8.2"].source == "MSA + Amendment 1"
    assert t.clauses["8.5"].source == "Amendment 3"
    assert t.clauses["9.1"].source == "MSA + Amendment 2"


def test_list_replaced_as_whole(contract):
    t = resolve(contract, date(2026, 6, 10))
    tiers = t.clauses["8.2"].clause.tiers
    assert [(x.min_qty, x.discount_pct) for x in tiers] == [
        (1500, Decimal("1.5")),
        (4000, Decimal("3.0")),
    ]
    assert t.clauses["8.2"].provenance["tiers"] == "Amendment 1"


def test_before_base_effective(contract):
    with pytest.raises(ResolutionError, match="before the base agreement MSA"):
        resolve(contract, date(2025, 12, 31))


def test_terminated_clause():
    c = contract_with(
        [
            {
                "id": "Amendment 4",
                "effective": "2026-11-20",
                "changes": {"10.2": {"terminated": True}},
            }
        ]
    )
    assert "10.2" in resolve(c, date(2026, 11, 19)).clauses
    assert "10.2" not in resolve(c, date(2026, 11, 20)).clauses


def test_terminate_unknown_clause():
    c = contract_with(
        [
            {
                "id": "Amendment 4",
                "effective": "2026-11-20",
                "changes": {"99.9": {"terminated": True}},
            }
        ]
    )
    with pytest.raises(ResolutionError, match=r"Amendment 4 .*clause 99\.9.*not in force"):
        resolve(c, date(2026, 12, 1))


def test_amendment_creates_clause(contract):
    t = resolve(contract, date(2026, 10, 15))
    assert t.clauses["8.5"].provenance == {
        name: "Amendment 3" for name in t.clauses["8.5"].provenance
    }
    assert t.clauses["8.5"].provenance["valid_to"] == "Amendment 3"


def test_new_clause_without_type():
    c = contract_with(
        [{"id": "Amendment 4", "effective": "2026-11-20", "changes": {"8.9": {"discount_pct": 2}}}]
    )
    with pytest.raises(ResolutionError, match=r"Amendment 4.*clause 8\.9.*no 'type'"):
        resolve(c, date(2026, 12, 1))


def test_invalid_merged_clause_names_amendment():
    c = contract_with(
        [{"id": "Amendment 4", "effective": "2026-11-20", "changes": {"7.1": {"collar_pct": 150}}}]
    )
    resolve(c, date(2026, 11, 19))  # still fine before it takes effect
    with pytest.raises(ResolutionError) as exc:
        resolve(c, date(2026, 11, 20))
    msg = str(exc.value)
    assert "Amendment 4" in msg and "clause 7.1" in msg and "collar_pct" in msg


def test_same_date_amendments_keep_list_order():
    c = contract_with(
        [
            {
                "id": "Amendment 4",
                "effective": "2026-11-20",
                "changes": {"10.2": {"discount_pct": 2}},
            },
            {
                "id": "Amendment 5",
                "effective": "2026-11-20",
                "changes": {"10.2": {"discount_pct": 1}},
            },
        ]
    )
    t = resolve(c, date(2026, 11, 20))
    assert t.clauses["10.2"].clause.discount_pct == 1
    assert t.clauses["10.2"].source == "MSA + Amendment 5"
    assert t.documents_in_force[-2:] == ["Amendment 4", "Amendment 5"]
