"""Read local PCFs and their aligned reference dates in one snapshot."""
from stock_analysis.domains.industries.portfolio_lookup import classification_paths
from .active_funds import NAMES
from .holdings import fund_details, rankings, positions


def _basket(conn, codes, day, reference, names, navs=None):
    headers = {}
    for row in conn.execute("""SELECT * FROM etf_pcf_snapshots WHERE trade_date=?
            AND definition_version='pcf-v1' AND source=exchange||'_pcf' ORDER BY revision""", (day,)):
        if row['code'] in codes:
            headers[row['code']] = row
    baskets = {}
    for code, row in headers.items():
        if row['previous_date'] != reference or not row['creation_unit']:
            continue
        lines = []
        for item in conn.execute('SELECT * FROM etf_pcf_components WHERE snapshot_id=? AND is_cash=0',
                                 (row['id'],)):
            market = {'101': 'sh', '102': 'sz'}.get(item['market_code'])
            if not market:
                continue
            key = market, item['security_code']
            names[key] = item['security_name']
            lines.append((key, None if item['substitution_flag'] == '2' else item['quantity']))
        if lines and navs is not None:
            navs[code] = float(row['nav']) if row['nav'] else None
        if lines:
            baskets[code] = row['creation_unit'], lines
    shares = {}
    for row in conn.execute("""SELECT code,total_shares FROM etf_daily_shares WHERE trade_date=?
            AND source IN ('sh_list','sz_list','sz_history')
            ORDER BY source='sz_list',revision""", (reference,)):
        if row['code'] in codes:
            shares[row['code']] = row['total_shares']
    return baskets, {f: q for f, q in shares.items() if q and q > 0}


def _window_edge(conn, codes, dates, day, today, names):
    remaining = set(codes)
    found = {}
    for date, ref in dates:
        if not remaining:
            break
        baskets, shares = today if date == day else _basket(conn, remaining, date, ref, names)
        for code in remaining.intersection(baskets, shares):
            found[code] = (date, baskets[code], shares[code])
            remaining.remove(code)
    return found


def _latest_unadjusted_close(conn, key):
    return conn.execute("""WITH raw AS (
        SELECT p.close, p.trade_date FROM instruments i
        JOIN raw_daily_prices p ON p.instrument_id=i.id
        WHERE i.exchange=?1 AND i.code=?2 AND p.source='tencent' AND p.close>0
        ORDER BY p.trade_date DESC LIMIT 1
    ), snapshot AS (
        SELECT close_price AS close, trade_date FROM market_trade_snapshot
        WHERE exchange=?1 AND security_code=?2 AND is_latest=1 AND close_price>0
        ORDER BY trade_date DESC, updated_at DESC, id DESC LIMIT 1
    )
    SELECT close, trade_date, 0 AS priority FROM raw
    UNION ALL
    SELECT close, trade_date, 1 AS priority FROM snapshot
    ORDER BY trade_date DESC, priority LIMIT 1""", key).fetchone()


def read(db, codes, day=None, pricing='latest', days=1):
    if pricing not in ('latest', 'prior'):
        raise ValueError('无效参考价格口径')
    with db.connection() as conn:
        marks = ','.join('?' for _ in codes)
        dates = [r[0] for r in conn.execute(f"""SELECT DISTINCT trade_date FROM etf_pcf_snapshots
                 WHERE code IN ({marks}) AND definition_version='pcf-v1' AND source=exchange||'_pcf'
                 ORDER BY trade_date DESC""", codes)]
        if day and day not in dates:
            raise ValueError('未找到所选清单日期')
        if not dates:
            return dict(dates=[])
        day = day or dates[0]
        prior = [r[0] for r in conn.execute("""SELECT trade_date FROM market_trading_calendar
                    WHERE trade_date<? ORDER BY trade_date DESC LIMIT ?""", (day, days + 1))]
        if not prior:
            raise ValueError('本地交易日历不足，无法对齐份额日期')
        ref = prior[0]
        names = {}
        navs = {}
        today = _basket(conn, codes, day, ref, names, navs)
        baseline = prior[days - 1] if len(prior) >= days else None
        available = set(dates)
        window = [(day, ref), *((date, previous) for date, previous in zip(prior[:days], prior[1:])
                                if date in available)]
        history_names = {}
        first = _window_edge(conn, codes, reversed(window), day, today, {})
        last = _window_edge(conn, first, window, day, today, history_names)
        previous, end, comparison = ({}, {}), ({}, {}), {}
        for code, (start_date, start_basket, start_shares) in first.items():
            end_date, end_basket, end_shares = last[code]
            if start_date == end_date:
                continue
            previous[0][code], previous[1][code] = start_basket, start_shares
            end[0][code], end[1][code] = end_basket, end_shares
            comparison[code] = dict(start=start_date, end=end_date, name=NAMES.get(code, code))
        cutoff = day if pricing == 'latest' else ref
        price_day = conn.execute("""SELECT max(trade_date) FROM market_trade_snapshot
            WHERE trade_date<=? AND is_latest=1 AND close_price>0""", (cutoff,)).fetchone()[0]
        lag = conn.execute("""SELECT count(*) FROM market_trading_calendar
            WHERE trade_date>? AND trade_date<=?""", (price_day, day)).fetchone()[0] if price_day else None
        paths = classification_paths(conn, day)
        quote_names = names.copy()
        change_keys = {key for _, lines in end[0].values() for key, quantity in lines if quantity}
        for key in change_keys:
            if key in history_names:
                quote_names.setdefault(key, history_names[key])
        quotes = {key: [None, None, paths[key[1]][1] if key[1] in paths else None, name]
                  for key, name in quote_names.items()}
        for row in conn.execute("""SELECT exchange,security_code,trade_date,close_price,change_rate
                FROM market_trade_snapshot WHERE trade_date IN (?,?) AND is_latest=1""", (price_day, day)):
            key = row['exchange'], row['security_code']
            if key in quotes:
                if row['trade_date'] == price_day:
                    quotes[key][0] = row['close_price']
                if row['trade_date'] == day:
                    quotes[key][1] = row['change_rate']
        change_quotes = {}
        for key in change_keys:
            quote = _latest_unadjusted_close(conn, key)
            if quote is not None:
                change_quotes[key] = (quote['close'], quote['trade_date'])
        rows = rankings(today, previous, quotes, end=end, change_quotes=change_quotes)
        for stock in rows:
            stock['industry_path'] = paths.get(stock['code'], ())
        funds = fund_details(today, navs, names)
        for fund in funds.values():
            for stock in fund['unknown']:
                path = paths.get(stock['code'])
                if path:
                    stock.update(industry=path[1], industry_path=path)
        return dict(dates=dates, day=day, days=days, baseline=baseline, reference=ref, count=len(codes), pcf=len(today[0]),
                    shares=len(today[1]), paired=len(comparison), comparison=comparison, securities=len(names),
                    priced=sum(bool(quotes[key][0]) for key in names),
                    price_day=price_day, lag=lag, funds=funds, rows=rows)


def trend(db, codes, day, code, days):
    """Read only the requested security and its funds, never whole daily baskets."""
    with db.connection() as conn:
        dates = [r[0] for r in conn.execute("""SELECT trade_date FROM market_trading_calendar
            WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?""", (day, days + 2))]
        if not dates or dates[0] != day:
            raise ValueError('清单日期不在交易日历中')
        refs = dict(zip(dates, dates[1:]))
        baskets = {d: {} for d in dates[:days + 1]}
        shares = {d: {} for d in baskets}
        marks = ','.join('?' for _ in codes)
        # Select the latest header even when the stock disappeared in a revision.
        rows = conn.execute(f"""SELECT h.trade_date,h.previous_date,h.code,h.creation_unit,
                c.quantity,c.substitution_flag,
                (SELECT total_shares FROM etf_daily_shares s
                 WHERE s.exchange=h.exchange AND s.code=h.code AND s.trade_date=h.previous_date
                   AND s.source IN ('sh_list','sz_list','sz_history')
                 ORDER BY s.source='sz_list' DESC,s.revision DESC LIMIT 1) AS total
            FROM etf_pcf_snapshots h INDEXED BY etf_pcf_date
            CROSS JOIN etf_pcf_components c INDEXED BY etf_component_security ON c.snapshot_id=h.id
            WHERE h.trade_date BETWEEN ? AND ? AND h.code IN ({marks})
              AND h.definition_version='pcf-v1' AND h.source=h.exchange||'_pcf'
              AND c.market_code IN ('101','102') AND c.security_code=? AND c.is_cash=0
              AND h.revision=(SELECT max(v.revision) FROM etf_pcf_snapshots v
                  WHERE v.exchange=h.exchange AND v.code=h.code AND v.trade_date=h.trade_date
                    AND v.source=h.source AND v.definition_version=h.definition_version)""",
            (min(baskets), day, *codes, code))
        for row in rows:
            d, fund = row['trade_date'], row['code']
            if refs.get(d) != row['previous_date'] or not row['creation_unit'] or not row['total']:
                continue
            lines = baskets[d].setdefault(fund, (row['creation_unit'], []))[1]
            lines.append((code, None if row['substitution_flag'] == '2' else row['quantity']))
            shares[d][fund] = row['total']
    # Include one baseline outside the visible window, never bridge a missing day.
    previous = None
    points = []
    for d in reversed(baskets):
        amounts, _ = positions(baskets[d], shares[d])
        total = float(sum(amounts[code].values())) if code in amounts else None
        change = total - previous if total is not None and previous is not None else None
        points.append(dict(day=d, quantity=total, change=change))
        previous = total
    return dict(points=points[-days:])
