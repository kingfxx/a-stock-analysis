"""Pure operating contribution and comparable-period calculations."""
from .company_history import complete_sum, duration, exposure, last, quarter


FLOWS = ('profit', 'sales', 'cash', 'fcf')
MOVES = ('bought', 'sold', 'credit', 'net', 'paid', 'tax')


def ratio(value, base, factor=1):
    if value is not None and base is not None and base > 0:
        return value / base * factor


def scale(value, weight):
    if weight == 0:
        return 0
    if value is not None and weight is not None:
        return value * weight


def statement(facts, q, annual=False):
    current = facts.get(last(q), {})
    previous = facts.get(last(q - 1), {})
    result = {}
    for key in ('profit', 'sales', 'cash', 'capex', 'equity'):
        amount, source = current.get(key, (None, ''))
        if key != 'equity' and not annual and q % 4 and amount is not None:
            prior, prior_source = previous.get(key, (None, ''))
            amount = amount - prior if prior is not None and source.split()[0] == prior_source.split()[0] else None
        result[key] = amount
    cash, capex = result['cash'], result['capex']
    result['fcf'] = cash - capex if None not in (cash, capex) else None
    result['sources'] = {key: source for key, (_, source) in current.items()}
    return result


def company_series(company, data, start, end):
    facts, trades, _ = data
    latest = max(trades.values(), default=(None, None, None))
    fixed = ratio(company['qty'], latest[1])
    company.update(shareDate=latest[0], capital=latest[1], fixed=fixed)
    series = {}
    for q in range(start, end + 1):
        stat = statement(facts, q)
        day, capital, price = trades.get((str(q // 4), q % 4), (None, None, None))
        prev = trades.get((str((q-1)//4), (q-1) % 4), (None, None))[1]
        histories = company['history']
        parts = [h[q] for h in histories if q in h]
        valid = bool(parts) and not company['errors']
        row = {k: complete_sum(p[k] for p in parts) if valid else None
               for k in (*MOVES, 'open', 'qty', 'cost', 'endCost')}
        row['costParts'] = [dict(broker=p['broker'], code=p['security'], value=p['endCost'], basis=p['basis'])
                            for p in parts if p['qty']]
        w = ratio(exposure(parts, capital, prev), duration(q)) if valid else None
        at_end = ratio(row['qty'], capital) if row['qty'] else row['qty']
        market = complete_sum(scale(p.get('hkMark', (None, None))[1] if p.get('hk') else price,
                                    p['qty']) for p in parts) if valid else None
        row.update(weight=w, shareDate=day, capital=capital, underlying=stat['profit'],
                   covered=bool(parts) or bool(company['errors']),
                   equity=scale(stat['equity'], at_end), sources=stat['sources'],
                   market=market, hkDays=[p['hkMark'][0] for p in parts if p.get('hkMark')],
                   fixedProfit=scale(stat['profit'], fixed),
                   trades=[t for p in parts for t in p['trades']],
                   segments=[dict(account=p['broker'], code=p['security'], spans=p['segments'])
                             for p in parts if p['open'] or p['trades']])
        for key in FLOWS:
            row[key] = scale(stat[key], w)
        series[q] = row
    return series


def mean(rows, key, qs):
    return ratio(complete_sum(scale(r[key], duration(q)) for r, q in zip(rows, qs)), sum(map(duration, qs)))


def period(company, series, data, qs, fixed, cumulative=False):
    facts, _, dividends = data
    rows = [series[q] for q in qs]
    first, final = rows[0], rows[-1]
    end = qs[-1]
    start = qs[0]
    opening = series.get(start-1, {})
    row = dict(code=company['code'], name=company['name'], open=first['open'], qty=final['qty'],
               cost=mean(rows, 'cost', qs), endCost=final['endCost'], weight=mean(rows, 'weight', qs),
               equity=final['equity'], initial=opening.get('equity'), market=final['market'],
               fixedProfit=complete_sum(r['fixedProfit'] for r in rows),
               quarters=[dict(date=last(q), **r) for q, r in zip(qs, rows)])
    for key in (*MOVES, *FLOWS):
        row[key] = complete_sum(r[key] for r in rows)
    row['distribution'] = None
    if cumulative:
        row['fixedProfit'] = scale(statement(facts, end, True)['profit'], company['fixed'])
    if fixed:
        w = company['fixed']
        stats = [statement(facts, end, True)] if cumulative else [statement(facts, q) for q in qs]
        for key in FLOWS:
            row[key] = scale(complete_sum(s[key] for s in stats), w)
        payments = [amount for day, amount in dividends.items() if start <= quarter(day) <= end]
        row.update(equity=scale(stats[-1]['equity'], w), fixedProfit=row['profit'],
                   weight=w, qty=company['qty'],
                   initial=scale(statement(facts, start-1)['equity'], w),
                   distribution=scale(sum(payments), w) if payments else None,
                   market=company['market'], cost=company['cost'])
    return row


def compare(row, prior):
    if not prior or None in (row['profit'], prior['profit']):
        return
    row['delta'] = row['profit'] - prior['profit']
    changes = []
    for curr, prev in zip(row['quarters'], prior['quarters']):
        if not prev['weight'] or not curr['weight']:
            changes.append(0)
        elif None not in (curr['underlying'], prev['underlying']):
            changes.append((curr['underlying'] - prev['underlying']) * prev['weight'])
        else:
            return
    row['operating'] = sum(changes)
    row['position'] = row['delta'] - row['operating']


def summarize(rows, fixed):
    result = {}
    for key in (*FLOWS, 'initial', 'equity', 'market', 'cost', 'fixedProfit', 'distribution',
                'net', 'paid', 'tax', 'operating', 'position'):
        result[key] = complete_sum(r.get(key) for r in rows) if rows else None
    profit, cost, market = result['profit'], result['cost'], result['market']
    payout = result['distribution'] if fixed else result['paid']
    initial, equity = result['initial'], result['equity']
    result.update(roe=ratio(profit, initial + equity, 200) if initial and equity and min(initial,equity)>0 else None,
                  pe=ratio(market, profit), pb=ratio(market, equity),
                  per10k=ratio(profit, cost, 10000), earnCost=ratio(profit, cost, 100),
                  earnMarket=ratio(profit, market, 100), yieldCost=ratio(payout, cost, 100),
                  yieldMarket=ratio(payout, market, 100), fcfYield=ratio(result['fcf'], market, 100),
                  payout=ratio(result['distribution'], profit, 100))
    return result


def reporting_windows(start, end, frequency, append_latest=False):
    for q in range(start, end + 1):
        if frequency == 'quarter':
            yield q, [q], False
        elif frequency == 'ttm':
            if q - 3 >= start:
                yield q, list(range(q-3, q+1)), True
        elif frequency == 'ytd' or q % 4 == 3 or q == end:
            yield q, list(range(max(start, q-q%4), q+1)), False
    if append_latest and end % 4 != 3 and end-start >= 3:
        yield end, list(range(end-3, end+1)), True


def had_position(row):
    return any(row[k] for k in ('open', 'qty', 'bought', 'sold', 'credit'))


def build_periods(companies, datasets, funds, start, end, mode, frequency, trailing=False):
    fixed = mode == 'fixed'
    series = {c['code']: company_series(c, datasets[c['code']], start-1, end) for c in companies}
    # The former yearly selector could request one additional trailing point.
    windows = reporting_windows(start, end, frequency, trailing and frequency == 'year')
    periods = []
    for q, qs, ttm in windows:
        rows, prior_rows, closed = [], [], []
        scope = {h[q]['broker'] for c in companies for h in c['history'] if q in h}
        comparable = qs[0] - 4 >= start and (fixed or all(
            (i in h) == (i-4 in h) for c in companies for h in c['history'] for i in qs))
        for c in companies:
            code = c['code']
            cumulative = frequency in ('year', 'ytd') and not ttm
            row = period(c, series[code], datasets[code], qs, fixed, cumulative)
            if comparable:
                prev = period(c, series[code], datasets[code], [i-4 for i in qs], fixed, cumulative)
                if fixed or any(t['covered'] for t in prev['quarters']):
                    prior_rows.append(prev)
                    if not fixed:
                        compare(row, prev)
                        if had_position(prev) and not had_position(row) and row['weight'] == 0:
                            sold = max((r['closedOn'] for h in c['history'] for i, r in h.items()
                                        if i < qs[0] and 'closedOn' in r), default=None)
                            closed.append(dict(code=code, name=c['name'], date=sold, prior=prev['profit'],
                                               profit=row['profit'], delta=row.get('delta')))
                    elif None not in (row['profit'], prev['profit']):
                        row['delta'] = row['profit'] - prev['profit']
            rows.append(row)
        covered = [r for r in rows if fixed or any(t['covered'] for t in r['quarters'])]
        active = [r for r in covered if fixed or r['weight'] != 0 or had_position(r)]
        cash_only = [r for r in covered if not fixed and r['weight'] == 0 and not had_position(r)
                     and any(t['trades'] for t in r['quarters'])]
        total = summarize(covered, fixed)
        if fixed:
            actual = [r for r in rows if any(t['covered'] for t in r['quarters'])]
            total['net'] = complete_sum(r['net'] for r in actual) if actual else None
        elif mode == 'current':
            total['fixedProfit'] = complete_sum(r['fixedProfit'] for r in rows)
        if len(qs) < 4:
            for key in ('pe', 'roe'):
                total[key] = None
        for key in ('incoming', 'outgoing', 'transfer'):
            total[key] = complete_sum(funds.get(i, {}).get(key) for i in qs)
        total['balance'] = funds.get(q, {}).get('balance')
        if prior_rows:
            a, b = summarize(prior_rows, fixed), total
            if None not in (b['profit'], a['profit']):
                b['change'] = b['profit'] - a['profit']
                b['growth'] = ratio(b['change'], a['profit'], 100)
                if not fixed and a['cost'] and b['cost'] and min(a['cost'], b['cost']) > 0:
                    b['size'] = (b['cost']-a['cost']) * a['profit'] / a['cost']
                    b['efficiency'] = b['change'] - b['size']
        periods.append(dict(date=last(q), ttm=ttm, count=len(qs), total=total, rows=active,
                            closed=closed, cashOnly=cash_only,
                            scope=sorted(scope), excluded=[r['name'] for r in rows if r not in covered]))
    return periods
