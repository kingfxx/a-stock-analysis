"""One local snapshot for both adjacent PCFs and their reference dates."""
from stock_analysis.domains.industries.portfolio_lookup import classification_paths
from .holdings import fund_details, rankings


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


def read(db, codes, day=None, pricing='latest'):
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
                    WHERE trade_date<? ORDER BY trade_date DESC LIMIT 2""", (day,))]
        if not prior:
            raise ValueError('本地交易日历不足，无法对齐份额日期')
        ref = prior[0]
        names = {}
        navs = {}
        today = _basket(conn, codes, day, ref, names, navs)
        previous = _basket(conn, codes, ref, prior[1], {}) if len(prior) > 1 else ({}, {})
        paired = set(codes).intersection(*today, *previous)
        cutoff = day if pricing == 'latest' else ref
        price_day = conn.execute("""SELECT max(trade_date) FROM market_trade_snapshot
            WHERE trade_date<=? AND is_latest=1 AND close_price>0""", (cutoff,)).fetchone()[0]
        lag = conn.execute("""SELECT count(*) FROM market_trading_calendar
            WHERE trade_date>? AND trade_date<=?""", (price_day, day)).fetchone()[0] if price_day else None
        paths = classification_paths(conn, day)
        quotes = {key: [None, None, paths[key[1]][1] if key[1] in paths else None, name]
                  for key, name in names.items()}
        for row in conn.execute("""SELECT exchange,security_code,trade_date,close_price,change_rate
                FROM market_trade_snapshot WHERE trade_date IN (?,?) AND is_latest=1""", (price_day, day)):
            key = row['exchange'], row['security_code']
            if key in quotes:
                if row['trade_date'] == price_day:
                    quotes[key][0] = row['close_price']
                if row['trade_date'] == day:
                    quotes[key][1] = row['change_rate']
        rows = rankings(today, previous, quotes)
        for stock in rows:
            stock['industry_path'] = paths.get(stock['code'], ())
        funds = fund_details(today, navs, names)
        for fund in funds.values():
            for stock in fund['unknown']:
                path = paths.get(stock['code'])
                if path:
                    stock.update(industry=path[1], industry_path=path)
        return dict(dates=dates, day=day, reference=ref, count=len(codes), pcf=len(today[0]),
                    shares=len(today[1]), paired=len(paired), securities=len(names),
                    priced=sum(bool(q[0]) for q in quotes.values()),
                    price_day=price_day, lag=lag, funds=funds, rows=rows)
