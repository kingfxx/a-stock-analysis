"""Quarterly exposure from end-of-day ledger intervals, without daily price reads."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .performance import POSITION_TYPES, _cash, position_change


def quarter(day):
    return int(day[:4]) * 4 + (int(day[5:7]) - 1) // 3


def first(q):
    return date(q // 4, q % 4 * 3 + 1, 1)


def last(q):
    return (first(q + 1) - timedelta(days=1)).isoformat()


def duration(q):
    return (first(q + 1) - first(q)).days


def complete_sum(values):
    values = list(values)
    return None if None in values else sum(values)


def intervals(events, closing, start, end):
    """One account and security. Only a reconciled zero opening is backfilled."""
    grouped = defaultdict(list)
    for e in events:
        grouped[quarter(e['event_date'])].append(e)
    qty, cost = 0, Decimal(0)
    invested = Decimal(0)
    result = {}
    for q in range(start, end + 1):
        cursor = first(q)
        row = dict(open=qty, bought=0, sold=0, credit=0, paid=0, tax=0, net=0, segments=[], trades=[])
        costs = []

        def extend(stop):
            days = (stop - cursor).days
            if days:
                row['segments'].append((cursor.isoformat(), days, qty))
                costs.append(None if cost is None else cost * days)

        for event in grouped[q]:
            day = date.fromisoformat(event['event_date'])
            extend(day)
            cursor = day
            kind = event['event_type']
            amount = _cash(event)
            if kind != 'stock_credit' and (qty or kind in POSITION_TYPES):
                invested = invested - amount if invested is not None and amount is not None else None
            row['trades'].append((day.isoformat(), event['source_label'], event['quantity'],
                                  float(amount) if amount is not None else None))
            if kind in ('dividend', 'dividend_tax'):
                key = 'paid' if kind == 'dividend' else 'tax'
                row[key] = complete_sum([row[key], float(amount) if amount is not None else None])
                continue
            if kind not in POSITION_TYPES or not event['quantity']:
                raise ValueError('未识别股份变动')
            change = position_change(event)
            if qty + change < 0:
                raise ValueError('期初持股缺失或卖出超过余额')
            if kind == 'stock_credit':
                row['credit'] += change
            else:
                row['net'] = complete_sum([row['net'], -float(amount) if amount is not None else None])
                if kind == 'sell':
                    row['sold'] -= change
                    if cost is not None:
                        cost = cost * (qty + change) / qty
                else:
                    row['bought'] += change
                    cost = None if cost is None or amount is None else cost - amount
            qty += change
            if not qty:
                row['closedOn'] = event['event_date']
                cost = Decimal(0)
                invested = Decimal(0)
        extend(first(q + 1))
        total = complete_sum(costs)
        row.update(qty=qty, cost=None if total is None else float(total / duration(q)),
                   endCost=float(invested) if invested is not None else None,
                   basis='流水估算' if qty else '空仓')
        result[q] = row
    if qty != closing:
        raise ValueError('流水股数与持仓对不上')
    return result


def exposure(rows, shares, previous):
    """A stock credit requires both sides of the capital change."""
    total = 0
    for row in rows:
        credits = [day for day, label, *_ in row['trades'] if label == '红股入账']
        if row['credit'] and (len(credits) != 1 or not previous or previous == shares):
            return None
        for day, days, qty in row['segments']:
            capital = previous if credits and day < credits[0] else shares
            if qty and not capital:
                return None
            if qty:
                total += qty * days / capital
    return total


def transfers(events, start, end):
    amounts = defaultdict(lambda: [0, 0])
    for event in events:
        kind = event['event_type']
        if kind in ('bank_transfer_in', 'bank_transfer_out'):
            pair = amounts[quarter(event['event_date'])]
            index = int(kind == 'bank_transfer_out')
            value = event['net_cash']
            pair[index] = complete_sum([pair[index], abs(float(value)) if value is not None else None])
    balance, result = 0, {}
    for q in range(start, end + 1):
        incoming, outgoing = amounts[q]
        delta = incoming - outgoing if None not in (incoming, outgoing) else None
        balance = complete_sum([balance, delta])
        result[q] = dict(incoming=incoming, outgoing=outgoing, transfer=delta, balance=balance)
    return result
