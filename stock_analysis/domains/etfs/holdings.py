"""Estimate observable basket positions. Missing baskets never imply a sale."""
from collections import defaultdict
from fractions import Fraction

from .active_funds import NAMES


def fund_details(today, navs, names):
    baskets, shares = today
    result = {}
    for code, (_, lines) in baskets.items():
        nav = navs[code]
        total = shares.get(code)
        unknown = [dict(code=key[1], name=names[key]) for key, qty in lines if not qty]
        result[code] = dict(name=NAMES.get(code, code), nav=nav, shares=total,
                            assets=nav * total if nav is not None and total else None,
                            unknown=unknown)
    return result


def positions(baskets, shares):
    result = defaultdict(dict)
    unknown = defaultdict(set)
    for fund in baskets.keys() & shares.keys():
        unit, lines = baskets[fund]
        for key, quantity in lines:
            if not quantity:
                unknown[key].add(fund)
                continue
            amounts = result[key]
            amounts[fund] = amounts.get(fund, 0) + Fraction(str(quantity)) * shares[fund] / unit
    return result, unknown


def rankings(today, previous, quotes):
    current, uncertain = positions(*today)
    old, old_uncertain = positions(*previous)
    rows = []
    for key, amounts in current.items():
        total = sum(amounts.values())
        prior = old.get(key, {})
        changes = {f: q - prior[f] for f, q in amounts.items() if f in prior}
        before = sum(prior[f] for f in changes)
        price, change, industry, name = quotes[key]
        delta = flow = None
        if changes:
            delta = sum(changes.values())
            flow = sum(prior[f] * (today[1][f] - previous[1][f]) / previous[1][f]
                       for f in changes)
        transitions = {f: '清单转正' for f in old_uncertain.get(key, ()) if f in amounts}
        transitions.update({f: '清单转零' for f in uncertain.get(key, ()) if f in prior})
        rows.append(dict(code=key[1], name=name, industry=industry, change=change,
                         price=price, quantity=float(total), value=float(total)*price if price else None,
                         changes={f: float(d) for f, d in changes.items()}, transitions=transitions,
                         partial=key in uncertain, delta=float(delta) if delta is not None else None,
                         rate=float(delta/before*100) if delta is not None and before else None,
                         flow=float(flow) if flow is not None else None,
                         allocation=float(delta-flow) if flow is not None else None,
                         funds=sorted(((f, float(q)) for f, q in amounts.items()),
                                      key=lambda item: (-item[1], item[0]))))
    return sorted(rows, key=lambda row: (-(row['value'] or 0), row['code']))
