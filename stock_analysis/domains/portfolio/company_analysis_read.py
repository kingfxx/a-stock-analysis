"""Read-only portfolio scope, reconciled account histories and issuer selection."""
from collections import defaultdict

from ..financials.portfolio_facts import read_facts
from .calculations import position_cost, position_included
from .company_history import complete_sum, first, intervals, last, quarter, transfers
from .company_metrics import build_periods
from .performance_events import IPO_CODES, normalize_events


ISSUERS = {('hk', '01919'): ('sh', '601919')}


def _events(conn, account, day):
    rows = [dict(row) for row in conn.execute("""
        SELECT id,event_date,event_type,source_label,exchange,code,name,asset_type,quantity,net_cash,gross_amount,fees
        FROM portfolio_ledger_entries WHERE account_id=? AND duplicate_of_id IS NULL AND event_date<=?
        ORDER BY event_date,coalesce(event_time,'23:59:59'),id""", (account, day))]
    prices = {}
    for row in rows:
        row['security'] = row['exchange'], row['code']
        if row['source_label'] == '新股申购确认缴款':
            security = row['exchange'] or 'sh', IPO_CODES.get(row['code'], row['code'])
            listing = conn.execute("""
                SELECT min(trade_date) FROM (
                  SELECT trade_date FROM portfolio_historical_closes WHERE exchange=? AND code=?
                  UNION ALL SELECT trade_date FROM raw_daily_prices p JOIN instruments i ON p.instrument_id=i.id
                  WHERE exchange=? AND code=?
                ) WHERE trade_date>?""", (*security, *security, row['event_date'])).fetchone()[0]
            if listing:
                prices[security] = {listing: True}
    return sorted(normalize_events(rows, prices), key=lambda e: e['event_date'])


def _positions(view):
    parts = defaultdict(dict)
    for row in view['positions']:
        if row['asset_type'] not in ('stock', 'hong_kong') or not row['quantity']:
            continue
        for p in row.get('accounts') or [row]:
            broker = p.get('broker') if view['scope'] == 'combined' else view['snapshot']['broker']
            parts[broker][p['exchange'], p['code']] = p
    return parts


def _account(conn, positions, snapshot, day, companies, warnings):
    broker = snapshot['broker']
    ledger = _events(conn, snapshot['account_id'], day)
    closes = {}
    for entry in conn.execute("""
        SELECT s.snapshot_date,p.exchange,p.code,p.quantity,p.cost_amount
        FROM portfolio_snapshots s JOIN portfolio_snapshot_positions p ON p.snapshot_id=s.id
        WHERE s.account_id=? AND s.session='close' AND s.snapshot_date<=?
          AND NOT EXISTS (SELECT 1 FROM portfolio_snapshots newer WHERE newer.supersedes_id=s.id)
        ORDER BY s.id""", (snapshot['account_id'], day)):
        stamp, market, symbol, count, amount = entry
        closes[stamp, market, symbol] = count, amount
    groups = defaultdict(list)
    for e in ledger:
        if e['asset_type'] in ('stock', 'hong_kong') or e['event_type'] == 'subscription':
            groups[e['security']].append(e)
    begin = ledger[0]['event_date'] if ledger else day
    estimated = any(e['event_type'] in ('buy','sell') and e['fees'] is None and e['net_cash'] is None
                    for events in groups.values() for e in events)
    warnings.append(f'{broker} · 流水自 {begin}，此前未覆盖' + ('，缺费成交按成交额估算' if estimated else ''))
    for key in sorted(set(groups) | set(positions)):
        if key[0] == 'hk' and key not in ISSUERS:
            warnings.append(f'{key[1]} 港股权益映射待核对，未合并')
            continue
        exchange, code = ISSUERS.get(key, key)
        p = positions.get(key)
        events = groups[key]
        name = p['name'] if p else events[-1]['name']
        c = companies.setdefault(code, dict(code=code, name=name, exchange=exchange, hk=False, parts=[],
                                            qty=0, market=0, cost=0, history=[], errors=[]))
        c['hk'] |= key[0] == 'hk'
        qty = p['quantity'] if p else 0
        if p:
            c['name'] = name
            cost = position_cost(p) if position_included(p) else None
            market = p.get('market_value') if position_included(p) else None
            c['qty'] += qty
            c['market'] = complete_sum([c['market'], float(market) if market is not None else None])
            c['cost'] = complete_sum([c['cost'], float(cost) if cost is not None else None])
            c['parts'].append(dict(broker=broker, code=key[1], qty=qty, cost=float(cost) if cost is not None else None,
                                   basis='成本金额' if p.get('cost_amount') is not None else '市值减盈亏'))
        try:
            history = intervals(events, qty, quarter(begin), quarter(day))
            for q, r in history.items():
                r.update(broker=broker, security=key[1], hk=key[0] == 'hk')
                count, amount = closes.get((last(q), *key), (None, None))
                if r['qty'] and count == r['qty'] and amount is not None:
                    r.update(endCost=float(amount), basis='券商收盘成本')
            if key[0] == 'hk' and p and p.get('exchange_rate'):
                fx = float(p['exchange_rate'])
                for stamp, price in conn.execute("""
                    SELECT trade_date,close FROM raw_daily_prices p JOIN instruments i ON i.id=p.instrument_id
                    WHERE exchange=? AND code=? AND source='tencent' AND trade_date BETWEEN ? AND ?
                    ORDER BY trade_date""", (*key, begin, day)):
                    q = quarter(stamp)
                    if price and stamp[:7] == last(q)[:7] and int(stamp[-2:]) >= 24:
                        history[q]['hkMark'] = (stamp, float(price)*fx)
                warnings.append(f'{key[1]} 历史市值按季末本地收盘价和快照固定汇率 {fx:g} 估算')
            c['history'].append(history)
        except ValueError as exc:
            c['errors'].append(f'{broker} {key[1]} · {exc}')
    return ledger


def read_analysis(conn, view, mode, codes, frequency, trailing):
    if not view['snapshot']:
        raise LookupError('请先导入持仓快照')
    day = view.get('position_date') or view['snapshot']['snapshot_date']
    accounts = ([entry['snapshot'] for entry in view['funds']] if view['scope'] == 'combined'
                else [view['snapshot']])
    positions = _positions(view)
    companies, ledger = {}, []
    warnings = list(view.get('projection_issues', []))
    for snapshot in accounts:
        ledger.extend(_account(conn, positions[snapshot['broker']], snapshot, day, companies, warnings))
    for broker in view.get('missing_accounts', []):
        warnings.append(f'{broker} 缺快照，未计入')
    options = sorted((c for c in companies.values() if mode == 'history' or c['qty']),
                     key=lambda c: -(c['market'] or 0))
    selected = [c for c in options if not codes or c['code'] in codes]
    if codes and len(selected) != len(codes):
        raise ValueError('所选公司不在本次持仓范围内')
    first_q = min((quarter(e['event_date']) for e in ledger), default=quarter(day))
    start = first_q
    if mode == 'fixed' and selected:
        earliest = []
        for c in selected:
            row = conn.execute("""
                SELECT min(period) FROM (
                  SELECT min(period) period FROM financial_reports f JOIN instruments i ON f.instrument_id=i.id
                  WHERE i.exchange=? AND i.code=? AND report_type='lrb'
                  UNION ALL SELECT min(report_date) FROM market_financial_income
                  WHERE exchange=? AND security_code=? AND is_latest=1
                )""", (c['exchange'], c['code'])*2).fetchone()
            if row[0]:
                earliest.append(quarter(row[0]))
        if earliest:
            start = max(earliest) // 4 * 4
    funds = transfers(ledger, first_q, quarter(day)) if ledger else {}
    data = {c['code']: read_facts(conn, c['exchange'], c['code'], first(min(start-1, quarter(day)-4)).isoformat(), day)
            for c in selected}
    end = max((quarter(d) for facts, _, _ in data.values() for d in facts if d == last(quarter(d))),
              default=start-1)
    activity = []
    for c in selected:
        for h in c['history']:
            for q, row in h.items():
                if q > end and row['trades']:
                    activity.append(dict(broker=row['broker'], code=row['security'], name=c['name'],
                                         date=first(q).isoformat(), trades=row['trades']))
    periods = build_periods(selected, data, funds, start, end, mode, frequency, trailing)
    for c in companies.values():
        del c['history']
    return dict(day=day, quote=view.get('quote_date', view['snapshot']['snapshot_date']),
                accounts=view['accounts'], companies=options, periods=periods, warnings=warnings, activity=activity,
                brokers=[a['broker'] for a in accounts], funds=funds.get(quarter(day)))
