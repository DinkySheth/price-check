"""Phase 6: renewal alerts."""

from datetime import date
from pathlib import Path

import pytest

from quote_engine.alerts import NOTICE_PASSED, NOTICE_UPCOMING, renewal_alerts
from quote_engine.loader import load_contract
from quote_engine.resolver import resolve

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def contract():
    return load_contract(FIX / "contract.json")


def test_before_deadline(contract):
    [a] = renewal_alerts(resolve(contract, date(2026, 6, 10)))
    assert a.kind == NOTICE_UPCOMING
    assert a.deadline == date(2026, 10, 2)
    assert a.days == 114


def test_on_deadline_day_is_still_open(contract):
    [a] = renewal_alerts(resolve(contract, date(2026, 10, 2)))
    assert a.kind == NOTICE_UPCOMING and a.days == 0


def test_after_deadline(contract):
    [a] = renewal_alerts(resolve(contract, date(2026, 11, 18)))
    assert a.kind == NOTICE_PASSED
    assert a.days == 47
    assert a.renews_from == date(2027, 1, 1)
    assert a.renew_months == 12


def test_on_term_end_still_alerts(contract):
    [a] = renewal_alerts(resolve(contract, date(2026, 12, 31)))
    assert a.kind == NOTICE_PASSED


def test_after_term_end(contract):
    assert renewal_alerts(resolve(contract, date(2027, 1, 1))) == []
