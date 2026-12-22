"""Current company quotes, separate from historical industry aggregates."""


def _change(value, baseline):
    if value is None or baseline is None or baseline <= 0:
        return None
    return (value / baseline - 1) * 100


def read_company_snapshot(db, period_caps):
    """Use one market date for the whole table, including companies with gaps."""
    with db.connection() as conn:
        day = conn.execute("""SELECT max(trade_date) FROM market_trade_snapshot
            WHERE is_latest=1 AND definition_version='em-valueanalysis-v1'""").fetchone()[0]
        if not day:
            return None
        previous_year = int(day[:4]) - 1
        baseline = conn.execute("""SELECT target_date FROM sw_cap_quarter_rosters
            WHERE quarter=?""", (f'{previous_year}Q4',)).fetchone()
        year_end = baseline[0] if baseline else None
        values = {}
        for row in conn.execute("""SELECT s.security_code,s.total_market_cap,s.pe_ttm,s.pb_mrq,
                    prior.total_market_cap AS year_end_cap
                FROM market_trade_snapshot s
                LEFT JOIN market_trade_snapshot prior ON prior.security_code=s.security_code
                    AND prior.exchange=s.exchange AND prior.trade_date=? AND prior.is_latest=1
                    AND prior.definition_version=s.definition_version
                WHERE s.trade_date=? AND s.is_latest=1 AND s.definition_version='em-valueanalysis-v1'
                    AND s.exchange IN ('sh','sz')""", (year_end, day)):
            code = row['security_code']
            if code not in period_caps:
                continue
            cap = row['total_market_cap']
            values[code] = dict(total_cap=cap, pe=row['pe_ttm'], pb=row['pb_mrq'],
                                ytd=_change(cap, row['year_end_cap']),
                                since_period=_change(cap, period_caps[code]['total_cap']))
    return dict(day=day, year_end=year_end, values=values)
