"""Estimate observable basket positions. Missing baskets never imply a sale."""
from collections import defaultdict
from fractions import Fraction


def positions(baskets, shares):
    result = defaultdict(dict)
    unknown = set()
    for fund in baskets.keys() & shares.keys():
        unit, lines = baskets[fund]
        for key, quantity in lines:
            if not quantity:
                unknown.add(key)
                continue
            amounts = result[key]
            amounts[fund] = amounts.get(fund, 0) + Fraction(str(quantity)) * shares[fund] / unit
    return result, unknown


def rankings(today, previous, quotes, comparable):
    current, uncertain = positions(*today)
    old, old_uncertain = positions(*previous)
    rows = []
    for key, amounts in current.items():
        total = sum(amounts.values())
        before = sum(old.get(key, {}).values())
        price, change, industry, name = quotes[key]
        delta = flow = None
        if comparable and key not in uncertain and key not in old_uncertain:
            delta = total - before
            flow = sum(q * (today[1][fund] - previous[1][fund]) / previous[1][fund]
                       for fund, q in old.get(key, {}).items())
        rows.append(dict(code=key[1], name=name, industry=industry, change=change,
                         quantity=float(total), value=float(total)*price if price else None,
                         partial=key in uncertain, delta=float(delta) if delta is not None else None,
                         rate=float(delta/before*100) if delta is not None and before else None,
                         flow=float(flow) if flow is not None else None,
                         allocation=float(delta-flow) if flow is not None else None,
                         funds=sorted(((f, float(q)) for f, q in amounts.items()),
                                      key=lambda item: (-item[1], item[0]))))
    return sorted(rows, key=lambda row: (-(row['value'] or 0), row['code']))
