from datetime import date, datetime, timedelta
from hashlib import sha256

from stock_analysis.collection.collection import SourceRequestFailed, begin_batch, finish_batch, parsed_source
from stock_analysis.collection.publication_counts import counts, published
from .parser import boundary, DAY, ZONE, unique_page, validate_order
from .storage import frozen, missing_since, publish, save_rank


def collect(db, ref, scope, source, now=lambda: datetime.now(ZONE)):
    day = date.fromisoformat(scope["day"])
    watch = scope["targets"]
    version = sha256(source.secret).hexdigest()[:16]
    universe = sha256(",".join(watch).encode()).hexdigest()[:16]
    http = source.http
    gaps = []

    def begin(kind, ticker=None):
        http.check_cancelled()
        return begin_batch(db,ref,"xueqiu."+kind,"xueqiu",day.isoformat(),(day+timedelta(days=1)).isoformat(),
            domain="xueqiu", frequency="daily", parser_version="xq-v2", universe_version=universe,
            scope=dict(code=ticker, evidence_mode="metadata_only", phase=kind))

    with db.connection() as conn:
        manual = scope.get("trigger") != "scheduled"
        top = frozen(conn,day,manual=manual)
    if not top or scope["mode"] == "check":
        batch = begin("ranking")
        try:
            names, sid = source.ranking(batch)
            acquired = now()
            http.check_cancelled()
            if scope["mode"] == "check":
                finish_batch(db,batch,"complete")
                return []
            with db.connection(write=True) as conn:
                save_rank(conn,day,acquired,names,sid,batch)
                top = frozen(conn,day,manual=manual)
            if not top:
                gaps.append("错过正式榜单窗口")
            finish_batch(db,batch,"complete","complete" if top else "partial",
                         result=dict(inserted=len(names),returned=len(names),revised=0,unchanged=0))
        except ValueError:
            finish_batch(db,batch,"failed","partial",error="榜单结构校验失败")
            if scope["mode"] == "check":
                raise
            gaps.append("榜单结构校验失败")

    def scan(ticker, history, floor):
        batch = begin("history" if history else "discussion",ticker)
        try:
            gap = scan_pages(db,ref,batch,ticker,day,source,now,version,
                             followed=ticker in watch,history=history,floor=floor)
            if gap:
                gaps.append(gap)
            return gap
        except Exception as exc:
            finish_batch(db,batch,"failed","partial",error=type(exc).__name__)
            raise

    history = []
    for ticker in dict.fromkeys(top + watch):
        with db.connection() as conn:
            done = conn.execute("SELECT max(followed) FROM xueqiu_coverage WHERE ticker=? AND day=? AND complete",
                                (ticker,day.isoformat())).fetchone()[0]
            floor = missing_since(conn,ticker,day)
            prior = conn.execute("""SELECT 1 FROM xueqiu_coverage c JOIN collection_batches b ON b.id=c.batch_id
                WHERE c.ticker=? AND b.dataset='xueqiu.history' AND b.scope_start=? AND b.status='complete'
                AND (b.coverage_status='complete' OR c.reason='达到可见页上限')""",(ticker,day.isoformat())).fetchone()
        if done is None or (ticker in watch and not done) or scope["mode"]=="review":
            if scan(ticker,False,day):
                continue
        if ticker in watch and floor != day and (not prior or scope['mode']=='review'):
            history.append((ticker,floor))
    for ticker,floor in history:
        scan(ticker,True,floor)
    return gaps


def scan_pages(db,ref,batch,ticker,day,source,now,version,*,followed,history=False,floor=None):
    """Publish closed segments in descending order, retaining each response's own batch."""
    http = source.http
    known, records = {}, []
    totals = counts(0)
    last, newest, oldest = None, None, None
    if now().timestamp()*1000 < boundary(day)+DAY:
        raise ValueError("目标窗口尚未闭合")
    cursor = day - timedelta(days=int(history))
    stalled = duplicates = 0
    for page in range(1,101):
        http.check_cancelled()
        with db.connection(write=True) as conn:
            conn.execute("""UPDATE collection_operations SET result_json=json_set(coalesce(result_json,'{}'),
                 '$.message',?,'$.network_requests',?) WHERE operation_id=?""",
                 (f"{ticker} · {cursor} · 第 {page} 页",http.requests,ref))
        sid = None
        try:
            (posts, maximum), sid = source.page(batch,ticker,page)
            http.check_cancelled()
            fresh = unique_page(posts,known)
            duplicates += len(posts) - len(fresh)
            if not fresh:
                stalled += 1
                if stalled >= 3 or page >= min(maximum,100):
                    reason = "连续三页没有新帖子" if stalled >= 3 else "达到可见页上限"
                    break
                continue
            stalled = 0
            last = validate_order(fresh,set(),last if last is not None else int(now().timestamp()*1000))
        except SourceRequestFailed as exc:
            reason = f"请求失败（{exc}）"
            break
        except ValueError:
            if sid:
                parsed_source(db,sid,error="跨页校验失败")
            reason = "分页校验失败"
            break
        newest = newest or fresh[0].created
        oldest = last
        records.extend((p,sid) for p in fresh)
        while oldest < boundary(cursor):
            http.check_cancelled()
            with db.connection(write=True) as conn:
                from .profile_guard import validate_version
                validate_version(conn, version)
                segment = publish(conn,ticker,cursor,batch,followed,records,oldest,newest,version)
                for key,value in segment.items():
                    totals[key] += value
            if not history or cursor == floor:
                finish_batch(db,batch,"complete","complete",result=dict(pages=page,duplicates=duplicates,**published(totals)))
                return
            cursor -= timedelta(days=1)
            records = [(p,s) for p,s in records if p.created < boundary(cursor)+DAY]
        reason = "达到可见页上限"
        if page >= maximum:
            break
    with db.connection(write=True) as conn:
        publish(conn,ticker,cursor,batch,followed,[],oldest,newest,version,reason)
    message = f"{ticker} 第{page}页 {cursor} {reason}"
    finish_batch(db,batch,"complete","partial",error=message,result=dict(pages=page,duplicates=duplicates,**published(totals)))
    return message
