"""Pure daily scoring, without rounding intermediate values."""
from statistics import mean, median


def score(values, base):
    if values is None or not base or not all(base):
        return None
    return 100 * sum(w*x/y for w,x,y in zip((0.2,0.5,0.3),values,base,strict=True))


def measures(counts, leaders):
    rows = [counts.get(code) for code in leaders]
    bases = {}
    for key, fn in (("median", median), ("mean", mean)):
        bases[key] = [fn(column) for column in zip(*rows)] if len(rows)==3 and all(rows) else None
    scores = {ticker:dict(values=values,**{key:score(values,base) for key,base in bases.items()})
              for ticker,values in counts.items()}
    return bases,scores
