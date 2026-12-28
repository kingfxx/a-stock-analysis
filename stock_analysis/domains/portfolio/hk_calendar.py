"""Hong Kong securities market full-day closures (HKEX CT/075/25)."""

from datetime import date, timedelta


HOLIDAYS = frozenset({
    '2026-01-01', '2026-02-17', '2026-02-18', '2026-02-19',
    '2026-04-03', '2026-04-06', '2026-04-07', '2026-05-01',
    '2026-05-25', '2026-06-19', '2026-07-01', '2026-10-01',
    '2026-10-19', '2026-12-25',
})


def hk_price_day(day):
    if day not in HOLIDAYS:
        return day
    prior = date.fromisoformat(day) - timedelta(days=1)
    while prior.weekday() >= 5 or prior.isoformat() in HOLIDAYS:
        prior -= timedelta(days=1)
    return prior.isoformat()


def mark_holidays(prices, valuation_days):
    """Only mark existing portfolio dates with the immediately preceding session."""
    for day in HOLIDAYS.intersection(valuation_days):
        prior = hk_price_day(day)
        if prior in prices:
            prices.setdefault(day, prices[prior])
