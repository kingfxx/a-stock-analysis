from datetime import date, datetime, timedelta
from hashlib import sha256

from stock_analysis.collection.collection import SourceRequestFailed, begin_batch, finish_batch, parsed_source
from stock_analysis.collection.publication_counts import counts, published
from .operations import SENTIMENT_BACKFILL
from .parser import boundary, DAY, ZONE, unique_page, validate_order
from .sentiment_storage import missing_input_days
from .storage import fill_post_links, frozen, missing_post_links, missing_since, publish, save_rank


def collect(db, ref, scope, source, now=lambda: datetime.now(ZONE)):
    day = date.fromisoformat(scope["day"])
    watch = scope["targets"]
    sentiment_targets = set(scope.get("sentiment_targets",watch))
    version = sha256(source.secret).hexdigest()[:16]
    universe = sha256(",".join(watch).encode()).hexdigest()[:16]
    if scope["mode"] == SENTIMENT_BACKFILL:
        if scope.get("link_only"):
            return collect_post_links(db,ref,scope,source,now,version,universe)
        return collect_sentiment_backfill(db,ref,scope,source,now,version,universe)
    http = source.http
    gaps = []

    def begin(kind, ticker=None, *, start=day, sentiment_days=()):
        http.check_cancelled()
        return begin_batch(db,ref,"xueqiu."+kind,"xueqiu",start.isoformat(),(day+timedelta(days=1)).isoformat(),
            domain="xueqiu", frequency="daily", parser_version="xq-v2", universe_version=universe,
            scope=dict(code=ticker, evidence_mode="metadata_only", phase=kind,
                       sentiment_days=[item.isoformat() for item in sorted(sentiment_days)]))

    with db.connection() as conn:
        manual = scope.get("trigger") != "scheduled"
        top = frozen(conn,day,manual=manual)
    window_only = scope["mode"] == "window"
    if not window_only and (not top or scope["mode"] == "check"):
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

    def scan(ticker, history, floor, *, sentiment_days=None, skipped=(), combined_history=False):
        kind = "history" if history or combined_history else "sentiment_discussion" if sentiment_days else "discussion"
        batch = begin(kind,ticker,start=floor if kind=="sentiment_discussion" else day,
                      sentiment_days=sentiment_days or ())
        try:
            selected_version = scope.get("sentiment_version") if not history and ticker in sentiment_targets else None
            gap = scan_pages(db,ref,batch,ticker,day,source,now,version,
                             followed=ticker in watch,history=history,floor=floor,sentiment_version=selected_version,
                             sentiment_days=sentiment_days,skipped=skipped)
            if gap:
                gaps.append(gap)
            return gap
        except Exception as exc:
            finish_batch(db,batch,"failed","partial",error=type(exc).__name__)
            raise

    history = []
    recent = [day-timedelta(days=offset) for offset in range(3)]
    for ticker in dict.fromkeys(watch if window_only else top + watch):
        needs_sentiment = set()
        covered = set()
        with db.connection() as conn:
            done = conn.execute("SELECT max(followed) FROM xueqiu_coverage WHERE ticker=? AND day=? AND complete",
                                (ticker,day.isoformat())).fetchone()[0]
            floor = missing_since(conn,ticker,day)
            prior = conn.execute("""SELECT 1 FROM xueqiu_coverage c JOIN collection_batches b ON b.id=c.batch_id
                WHERE c.ticker=? AND b.dataset='xueqiu.history' AND b.scope_start=? AND b.status='complete'
                AND (b.coverage_status='complete' OR c.reason='达到可见页上限')""",(ticker,day.isoformat())).fetchone()
            if scope["mode"]=="incremental" and scope.get("sentiment_version") and ticker in sentiment_targets:
                covered = {date.fromisoformat(row[0]) for row in conn.execute(
                    "SELECT day FROM xueqiu_coverage WHERE ticker=? AND day BETWEEN ? AND ? AND complete AND followed",
                    (ticker,recent[-1].isoformat(),day.isoformat()))}
                needs_sentiment = missing_input_days(conn,ticker,recent,covered)
        needs_history = not window_only and ticker in watch and floor != day and (not prior or scope["mode"]=="review")
        if needs_sentiment:
            oldest = min(needs_sentiment)
            limit = (min(floor,oldest) if floor else None) if needs_history else oldest
            scan(ticker,False,limit,sentiment_days=needs_sentiment,skipped=covered-needs_sentiment,
                 combined_history=needs_history)
            continue
        if done is None or (ticker in watch and not done) or scope["mode"] in ("review","window"):
            if scan(ticker,False,day):
                continue
        if needs_history:
            history.append((ticker,floor))
    for ticker,floor in history:
        scan(ticker,True,floor)
    return gaps


def collect_sentiment_backfill(db,ref,scope,source,now,version,universe):
    start,end = date.fromisoformat(scope["start"]),date.fromisoformat(scope["end"])
    output = []
    for ticker in scope["sentiment_targets"]:
        source.http.check_cancelled()
        with db.connection() as conn:
            covered = {date.fromisoformat(row[0]) for row in conn.execute(
                "SELECT day FROM xueqiu_coverage WHERE ticker=? AND day BETWEEN ? AND ? AND complete",
                (ticker,start.isoformat(),end.isoformat()))}
            reused = covered-missing_input_days(conn,ticker,covered,covered)
        newest = end
        while newest in reused:
            if newest==start:
                newest = None
                break
            newest -= timedelta(days=1)
        batch = begin_batch(db,ref,"xueqiu.sentiment_backfill","xueqiu",start.isoformat(),
            (end+timedelta(days=1)).isoformat(),domain="xueqiu",frequency="daily",parser_version="xq-v2",
            universe_version=universe,scope=dict(code=ticker,evidence_mode="metadata_only",
                reused_days=[day.isoformat() for day in sorted(reused)]))
        if newest is None:
            finish_batch(db,batch,"reused","complete",result=published(counts(0)))
            continue
        oldest = start
        while oldest in reused:
            oldest += timedelta(days=1)
        try:
            gap = scan_pages(db,ref,batch,ticker,newest,source,now,version,followed=True,floor=oldest,
                             sentiment_version=scope["sentiment_version"],skipped=reused,backfill=True)
            if gap:
                output.append(gap)
        except Exception as exc:
            finish_batch(db,batch,"failed","partial",error=type(exc).__name__)
            raise
    return output


def collect_post_links(db,ref,scope,source,now,version,universe):
    first,last = date.fromisoformat(scope["start"]),date.fromisoformat(scope["end"])
    output = []
    for ticker in scope["targets"]:
        source.http.check_cancelled()
        with db.connection() as conn:
            targets = missing_post_links(conn,ticker,first,last)
        count = sum(map(len,targets.values()))
        batch = begin_batch(db,ref,"xueqiu.sentiment_backfill","xueqiu",first.isoformat(),
            (last+timedelta(days=1)).isoformat(),domain="xueqiu",frequency="daily",parser_version="xq-v2",
            universe_version=universe,scope=dict(code=ticker,evidence_mode="metadata_only",link_targets=count))
        if not targets:
            finish_batch(db,batch,"reused","complete",result=published(counts(0)))
            continue
        gap = scan_pages(db,ref,batch,ticker,max(targets),source,now,version,followed=True,
                         floor=min(targets),link_targets=targets)
        if gap:
            output.append(gap)
    return output


def scan_pages(db,ref,batch,ticker,day,source,now,version,*,followed,history=False,floor=None,
               sentiment_version=None,sentiment_days=None,skipped=(),backfill=False,link_targets=None):
    """Publish closed segments in descending order, retaining each response's own batch."""
    http = source.http
    link_only = link_targets is not None
    link_count = sum(map(len,link_targets.values())) if link_only else 0
    known, records, inputs = {}, [], {}
    if sentiment_version or hasattr(source, "sentiment_enabled"):
        source.sentiment_enabled = sentiment_version is not None
    capture_days = sentiment_days if sentiment_days is not None else {day} if sentiment_version else set()
    capture_starts = [boundary(item) for item in capture_days]
    capture_range = (boundary(floor),boundary(day)+DAY) if backfill else None
    errors = []
    missing_text = []
    totals = counts(0)
    if link_only:
        totals["enriched"] = 0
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
        if capture_range:
            inputs.update((p.id,source.sentiment_inputs[p.id]) for p in fresh
                          if capture_range[0] <= p.created < capture_range[1])
        elif capture_days:
            inputs.update((p.id,source.sentiment_inputs[p.id]) for p in fresh
                          if any(start <= p.created < start+DAY for start in capture_starts))
        while oldest < boundary(cursor):
            http.check_cancelled()
            if link_only and cursor in link_targets:
                with db.connection(write=True) as conn:
                    from .profile_guard import validate_version
                    validate_version(conn, version)
                    totals["returned"] += fill_post_links(conn,ticker,cursor,records,link_targets[cursor])
                    pending = missing_post_links(conn,ticker,floor,day)
                    totals["enriched"] = link_count-sum(map(len,pending.values()))
                    conn.execute("""UPDATE collection_batches SET result_json=json_set(
                        coalesce(result_json,'{}'),'$.enriched',?) WHERE id=?""",(totals["enriched"],batch))
            elif not link_only and cursor not in skipped:
                with db.connection(write=True) as conn:
                    from .profile_guard import validate_version
                    validate_version(conn, version)
                    options = {"sentiment": (ref,sentiment_version,inputs,backfill or sentiment_days is not None)
                               } if backfill or cursor in capture_days else {}
                    segment = publish(conn,ticker,cursor,batch,followed,records,oldest,newest,version,**options)
                    sentiment_error = segment.pop("sentiment_error",None)
                    if sentiment_error:
                        errors.append(f"{cursor} {sentiment_error}")
                    if backfill and missing_input_days(conn,ticker,(cursor,),{cursor}):
                        missing_text.append(cursor.isoformat())
                    for key,value in segment.items():
                        totals[key] += value
            if (not history and not backfill and not link_only and sentiment_days is None) or cursor == floor or (
                    link_only and totals["enriched"] == link_count):
                remaining = link_count-totals.get("enriched",0)
                message = f"{ticker} 仍有 {remaining} 条缺原帖链接或作者昵称" if remaining else None
                finish_batch(db,batch,"complete","partial" if message else "complete",error=message,result=dict(
                    pages=page,duplicates=duplicates,sentiment_error=errors or None,
                    **({"missing_text_days":missing_text} if backfill else {}),**published(totals)))
                return f"{ticker} 正文入队失败（{'、'.join(errors)}）" if errors else message
            cursor -= timedelta(days=1)
            records = [(p,s) for p,s in records if p.created < boundary(cursor)+DAY]
        reason = "达到可见页上限"
        if page >= maximum:
            break
    if not link_only and cursor not in skipped:
        with db.connection(write=True) as conn:
            publish(conn,ticker,cursor,batch,followed,[],oldest,newest,version,reason)
    message = f"{ticker} 第{page}页 {cursor} {reason}"
    result = published(totals)
    if newest is None:
        result.pop("returned",None)
    finish_batch(db,batch,"complete","partial",error=message,result=dict(
        pages=page,duplicates=duplicates,sentiment_error=errors or None,
        **({"missing_text_days":missing_text} if backfill else {}),**result))
    return message
