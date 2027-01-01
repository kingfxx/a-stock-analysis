from bisect import bisect_right
from datetime import date, timedelta

from stock_analysis.domains.stocks.price_service import active_adjusted_closes
from .codec import KINDS, decode_ticker
from .metrics import measures
from .parser import symbol, boundary, DAY
from .sentiment_read import daily_series
from .storage import selected_rankings


def report(db, code):
    target = symbol(code)
    with db.connection() as conn:
        dates = [r[0] for r in conn.execute("SELECT day FROM xueqiu_coverage UNION SELECT day FROM xueqiu_rankings ORDER BY day")]
        if not dates:
            return dict(target=target,days=[])
        calendar = {r[0] for r in conn.execute("SELECT trade_date FROM market_trading_calendar")}
        first,last = (min(calendar),max(calendar)) if calendar else (None,None)
        sorted_sessions = sorted(calendar)
        prices = {}
        previous = None
        for day, close in active_adjusted_closes(conn,code,dates[0],dates[-1]):
            if day in calendar or not (first and first<=day<=last):
                change = None
                if previous is not None:
                    prev_day, prev_close = previous
                    next_idx = bisect_right(sorted_sessions,prev_day)
                    gap = next_idx < len(sorted_sessions) and sorted_sessions[next_idx] < day
                    if not gap and prev_close>0 and close>0:
                        change = round((close/prev_close-1)*100,4)
                if day>=dates[0]:
                    prices[day] = [close,change]
                previous = (day,close)
        snapshots = {}
        for r in selected_rankings(conn):
            snapshots.setdefault(r["day"],[]).append(dict(ticker=r["ticker"],name=r["name"],time=r["obtained_at"],official=bool(r["official"])))
        covered = {}
        watches = {}
        for day,ticker,complete,followed in conn.execute("""
                SELECT day,ticker,max(complete),max(followed)
                FROM xueqiu_coverage GROUP BY day,ticker ORDER BY day,ticker"""):
            if followed:
                watches.setdefault(day,[]).append(ticker)
            if complete:
                covered.setdefault(day,{})[ticker]=[0,0,0,0]
        first_day = date.fromisoformat(dates[0])
        start = boundary(first_day)
        sentiment = daily_series(conn,target,start,boundary(date.fromisoformat(dates[-1]))+DAY)
        for code_id,offset,p,u,a,unknown in conn.execute("""
            SELECT ticker_id, (created_ms-?)/86400000 AS n, count(*),count(DISTINCT author),
                   count(DISTINCT CASE WHEN kind=? THEN author END),sum(author IS NULL)
            FROM xueqiu_posts p WHERE created_ms>=? AND NOT EXISTS (
              SELECT 1 FROM xueqiu_posts q WHERE q.ticker_id=p.ticker_id AND q.post_id=p.post_id AND q.revision>p.revision)
            GROUP BY ticker_id,n""",(start,KINDS["independent"],start)):
            ticker = decode_ticker(code_id)
            day=(date.fromisoformat(dates[0])+timedelta(days=offset)).isoformat()
            if ticker in covered.get(day,{}):
                covered[day][ticker]=[p,u,a,unknown]
    days=[]
    cursor=first_day
    while cursor.isoformat()<=dates[-1]:
        day=cursor.isoformat()
        rows=covered.get(day,{})
        board=snapshots.get(day,[])
        bases,scores=measures({k:v[:3] for k,v in rows.items()},[r["ticker"] for r in board[:3]])
        for key,row in scores.items():
            row["unknown"]=rows[key][3]
        category="交易日" if day in calendar else "非交易日" if first and first<=day<=last else "日历未知"
        offset = (cursor-first_day).days
        days.append(dict(day=day,weekend=cursor.weekday()>=5,category=category,board=board,
                         bases=bases,scores=scores,watch=watches.get(day,[]),sentiment=sentiment.get(offset,[])))
        cursor+=timedelta(days=1)
    return dict(target=target,days=days,prices=prices)
