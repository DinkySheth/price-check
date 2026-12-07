"""Contract alerts: auto-renewal notice deadlines (section 4.7)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from quote_engine.models import Renewal
from quote_engine.resolver import ResolvedTerms

NOTICE_PASSED = "notice_passed"
NOTICE_UPCOMING = "notice_upcoming"


@dataclass
class Alert:
    clause_id: str
    title: str
    source: str
    kind: str  # "notice_passed" | "notice_upcoming"
    term_end: date
    notice_days: int
    deadline: date
    days: int  # days since the deadline (passed) or days left (upcoming)
    renew_months: int
    renews_from: date


def renewal_alerts(terms: ResolvedTerms) -> list[Alert]:
    on = terms.on_date
    alerts = []
    for rc in terms.of_type(Renewal):
        c: Renewal = rc.clause
        if on > c.term_end:
            continue
        deadline = c.term_end - timedelta(days=c.notice_days)
        passed = on > deadline
        alerts.append(
            Alert(
                clause_id=rc.id,
                title=c.title,
                source=rc.source,
                kind=NOTICE_PASSED if passed else NOTICE_UPCOMING,
                term_end=c.term_end,
                notice_days=c.notice_days,
                deadline=deadline,
                days=(on - deadline).days if passed else (deadline - on).days,
                renew_months=c.renew_months,
                renews_from=c.term_end + timedelta(days=1),
            )
        )
    return alerts
