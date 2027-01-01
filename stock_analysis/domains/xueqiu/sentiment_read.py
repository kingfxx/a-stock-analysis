from collections import Counter
from datetime import date, datetime, timedelta
import json

from .codec import ticker_id, decode_time
from .operations import SENTIMENT_BACKFILL
from .parser import boundary, closed_day, DAY, symbol, ZONE
from .sentiment_parser import CONTENT_TYPES, STANCES
from .sentiment_storage import KEY, clock


def task_status(conn):
    prefs = conn.execute("SELECT model FROM ai_analysis_preferences WHERE id=1").fetchone()
    counts = dict(conn.execute(f"""SELECT r.status,count(*) FROM xueqiu_sentiment_inputs q
        JOIN xueqiu_post_sentiment r USING({KEY}) GROUP BY r.status"""))
    return dict(model=prefs[0] if prefs else None, queue=counts)


def attach_run_progress(conn, runs):
    """Project the postprocessing state without changing the collector's lifecycle."""
    for run in runs:
        scope = run.get("scope") or {}
        if not scope.get("link_only"):
            continue
        ref = run.get("operation_ref") or run.get("operation_id")
        stocks = [dict(row) for row in conn.execute("""SELECT code,
            json_extract(scope_json,'$.link_targets') AS targets,
            coalesce(json_extract(result_json,'$.enriched'),0) AS updated,error
            FROM collection_batches WHERE operation_id=? AND dataset='xueqiu.sentiment_backfill' ORDER BY id""",(ref,))]
        run["link_backfill"] = dict(start=scope["start"],end=scope["end"],stocks=stocks)
    if not any((run.get("scope") or {}).get("sentiment") for run in runs):
        return
    today = boundary(closed_day(datetime.now(ZONE))) + DAY
    used = conn.execute("""SELECT coalesce(sum(item_count),0) FROM xueqiu_sentiment_batches
                           WHERE started_us>=?""", (today*1000,)).fetchone()[0]
    paused = conn.execute("SELECT max(pause_until_us) FROM xueqiu_sentiment_batches WHERE pause_until_us>?",
                          (clock(),)).fetchone()[0]
    for run in runs:
        scope = run.get("scope") or {}
        if not scope.get("sentiment"):
            continue
        version = scope.get("sentiment_version")
        ref = run.get("operation_ref") or run.get("operation_id")
        backfill = _backfill_progress(conn,ref,scope) if scope.get("mode")==SENTIMENT_BACKFILL else None
        model = conn.execute("SELECT model FROM xueqiu_sentiment_versions WHERE id=?", (version,)).fetchone()
        counts, last_update = {}, None
        if version and scope.get("day") and scope.get("targets"):
            day = date.fromisoformat(scope["day"])
            start = boundary(date.fromisoformat(scope["start"])) if backfill is not None else boundary(day-timedelta(days=2))
            counts_rows = conn.execute("""SELECT r.status,count(*),max(r.updated_us)
                FROM json_each(?) t CROSS JOIN xueqiu_posts p INDEXED BY xq_time
                JOIN xueqiu_post_sentiment r
                  ON (r.ticker_id,r.post_id,r.post_revision,r.version_id)=(p.ticker_id,p.post_id,p.revision,?)
                JOIN collection_sources s ON s.id=r.first_source_id
                JOIN collection_batches b ON b.id=s.batch_id
                WHERE p.ticker_id=t.value AND p.created_ms>=? AND p.created_ms<? AND b.operation_id=?
                GROUP BY r.status""", (json.dumps([ticker_id(t) for t in scope["targets"]]),
                                       version,start,boundary(day)+DAY,ref)).fetchall()
            counts = {row[0]:row[1] for row in counts_rows}
            last_update = max((row[2] for row in counts_rows),default=None)
        batches = conn.execute("""SELECT count(*),coalesce(sum(status='succeeded'),0),sum(input_tokens),
              sum(output_tokens),max(finished_us) FROM xueqiu_sentiment_batches WHERE operation_id=?""", (ref,)).fetchone()
        latest = conn.execute("""SELECT error_code FROM xueqiu_sentiment_batches
            WHERE operation_id=? ORDER BY id DESC LIMIT 1""", (ref,)).fetchone()
        running, queued = counts.get("running",0), counts.get("queued",0)
        incomplete = any(counts.get(k,0) for k in ("failed","expired","cancelled"))
        if backfill:
            incomplete = incomplete or any(item["unverified"] or item["missing_text_days"] for item in backfill["stocks"])
        budget = scope.get("sentiment_budget")
        can_queue = queued and run["status"] in ("running","complete","failed") and not run.get("cancel_requested")
        budget_exhausted = bool(can_queue and budget is not None and used >= budget)
        active = bool(running or (can_queue and not budget_exhausted))
        if running:
            phase = "ai_running"
        elif budget_exhausted:
            phase = "ai_budget"
        elif not active:
            phase = "ai_partial" if incomplete or not model or (queued and run.get("cancel_requested")) else "complete"
        elif paused:
            phase = "ai_paused"
        else:
            phase = "ai_running" if counts.get("classified") else "ai_queued"
        run["sentiment"] = dict(model=model[0] if model else None, counts=counts, active=active,
            phase=phase, batch_count=batches[0], succeeded_batches=batches[1], input_tokens=batches[2],
            output_tokens=batches[3], last_error=latest[0] if latest else None,
            paused_until=decode_time(paused) if phase=="ai_paused" else None, budget=budget, submitted_today=used)
        if backfill is not None:
            run["sentiment"]["backfill"] = backfill
        if run["status"]=="complete":
            run["display_status"] = "complete" if phase=="ai_budget" else phase
            last_activity = batches[4] if phase=="ai_budget" else last_update
            run["display_finished_at"] = None if active else max(
                (value for value in (run.get("finished_at"),decode_time(last_activity)) if value),default=None)


def _backfill_progress(conn,ref,scope):
    start,end = scope["start"],scope["end"]
    first,last = date.fromisoformat(start),date.fromisoformat(end)
    step = timedelta(days=1)
    stocks = []
    for row in conn.execute("""SELECT b.code,b.status,b.scope_json,b.result_json,b.error,
        (SELECT group_concat(day) FROM (SELECT day FROM xueqiu_coverage c
          WHERE c.batch_id=b.id AND c.complete ORDER BY day)) AS verified
        FROM collection_batches b WHERE b.operation_id=? AND b.dataset='xueqiu.sentiment_backfill' ORDER BY b.id""",(ref,)):
        reused = json.loads(row["scope_json"]).get("reused_days",[])
        verified = row["verified"].split(",") if row["verified"] else []
        missing = json.loads(row["result_json"] or "{}").get("missing_text_days",[])
        ranges = []
        cursor = first
        for day in sorted(date.fromisoformat(value) for value in reused+verified):
            if cursor<day:
                ranges.append((cursor.isoformat(),(day-step).isoformat()))
            cursor = day+step
        if cursor<=last:
            ranges.append((cursor.isoformat(),end))
        stocks.append(dict(code=row["code"],status=row["status"],reused=reused,verified=verified,
                           unverified=(last-first).days+1-len(reused)-len(verified),unverified_ranges=ranges,
                           missing_text_days=missing,error=row["error"]))
    return dict(start=start,end=end,stocks=stocks)


def daily_series(conn, ticker, start, end):
    """Summarize the last observed input for each current post and analysis version."""
    rows = conn.execute("""WITH latest AS (
        SELECT (p.created_ms - ?) / 86400000 AS day_offset,r.version_id,r.status,r.stance,
          row_number() OVER (PARTITION BY r.post_id,r.post_revision,r.version_id
                            ORDER BY s.obtained_at DESC,s.id DESC) AS freshness
        FROM xueqiu_posts p JOIN xueqiu_post_sentiment r
          ON (p.ticker_id,p.post_id,p.revision)=(r.ticker_id,r.post_id,r.post_revision)
        JOIN collection_sources s ON s.id=r.last_source_id
        WHERE p.ticker_id=? AND p.created_ms>=? AND p.created_ms<? AND NOT EXISTS (
          SELECT 1 FROM xueqiu_posts later WHERE (later.ticker_id,later.post_id)=(p.ticker_id,p.post_id)
            AND later.revision>p.revision))
        SELECT r.day_offset,r.version_id,v.model,sum(r.status='classified') AS analyzed,
          count(CASE WHEN r.stance=1 THEN 1 END) AS bullish,count(CASE WHEN r.stance=2 THEN 1 END) AS bearish,
          count(CASE WHEN r.stance=3 THEN 1 END) AS neutral,count(CASE WHEN r.stance=4 THEN 1 END) AS unknown
        FROM latest r JOIN xueqiu_sentiment_versions v ON v.id=r.version_id
        WHERE r.freshness=1
        GROUP BY r.day_offset,r.version_id ORDER BY r.day_offset,r.version_id DESC""",
        (start,ticker_id(ticker),start,end))
    results = {}
    for row in rows:
        item = dict(row)
        results.setdefault(item.pop("day_offset"), []).append(item)
    return results


def report(db, code, day, version=None, offset=0, *, content_type=None, stance=None, author=None, author_name=None, days=None):
    last = date.fromisoformat(day)
    if days not in (None, "7", "30", "60", "all"):
        raise ValueError("日期范围无效")
    length = int(days or 1) if days != "all" else None
    first = last - timedelta(days=min(length-1,last.toordinal()-1)) if length is not None else None
    ticker = symbol(code)
    if not 0 <= offset < 2**63-50 or version is not None and version <= 0:
        raise ValueError("分析版本或偏移量无效")
    if any(value is not None and (not isinstance(value,str) or len(value)>128) for value in (author,author_name)):
        raise ValueError("作者筛选无效")
    params = dict(code=ticker_id(ticker),start=boundary(first) if first else -(2**63),
                  end=boundary(last)+DAY,offset=offset,author=(author or "").strip(),author_name=author_name,
                  first=first.isoformat() if first else "0001-01-01",last=last.isoformat())
    for key, value, options in (("content_type", content_type, CONTENT_TYPES), ("stance", stance, STANCES)):
        if value is not None and value not in options:
            raise ValueError("内容类型或立场筛选无效")
        params[key] = options.index(value)+1 if value is not None else None
    with db.connection() as conn:
        covered = conn.execute("""SELECT count(DISTINCT day) FROM xueqiu_coverage
            WHERE ticker=? AND day BETWEEN ? AND ? AND complete""", (ticker,params["first"],params["last"])).fetchone()[0]
        versions = [dict(row) for row in conn.execute("""SELECT DISTINCT v.id,v.model,v.prompt_version,v.input_version,v.output_version
            FROM xueqiu_posts p JOIN xueqiu_post_sentiment r
            ON (p.ticker_id,p.post_id,p.revision)=(r.ticker_id,r.post_id,r.post_revision)
            JOIN xueqiu_sentiment_versions v ON v.id=r.version_id
            WHERE p.ticker_id=:code AND p.created_ms>=:start AND p.created_ms<:end ORDER BY v.id DESC""", params)]
        params["version"] = selected = version or (versions[0]["id"] if versions else None)
        if version and not any(row["id"] == version for row in versions):
            raise ValueError("该范围没有指定的分析版本")
        current_posts = """WITH current_posts AS (
            SELECT p.post_id,p.ticker_id,p.revision,p.created_ms,p.author_user_id
            FROM xueqiu_posts p
            WHERE p.ticker_id=:code AND p.created_ms>=:start AND p.created_ms<:end AND NOT EXISTS (
                SELECT 1 FROM xueqiu_posts later WHERE (later.ticker_id,later.post_id)=(p.ticker_id,p.post_id)
                AND later.revision>p.revision)) """
        author_names = [row[0] for row in conn.execute(current_posts + """SELECT DISTINCT a.screen_name
            FROM current_posts p JOIN xueqiu_author_profiles a ON a.user_id=p.author_user_id
            ORDER BY a.screen_name COLLATE NOCASE,a.screen_name""",params)]
        current = current_posts + """, posts AS (
            SELECT p.post_id,p.created_ms,p.author_user_id,a.screen_name AS author_name,
                   coalesce(r.status,'not_queued') AS status,r.content_type,r.stance,r.reason,r.flags,
                   r.updated_us,r.batch_id,
                   (:author='' OR instr(lower(coalesce(a.screen_name,'')),lower(:author))>0)
                   AND (:author_name IS NULL OR a.screen_name=:author_name)
                   AND (:content_type IS NULL OR r.content_type=:content_type)
                   AND (:stance IS NULL OR r.stance=:stance) AS matched
            FROM current_posts p LEFT JOIN xueqiu_author_profiles a ON a.user_id=p.author_user_id
            LEFT JOIN xueqiu_post_sentiment r
              ON (r.ticker_id,r.post_id,r.post_revision,r.version_id)=(p.ticker_id,p.post_id,p.revision,:version)
              AND r.input_sha256=(
                SELECT q.input_sha256 FROM xueqiu_post_sentiment q JOIN collection_sources s ON s.id=q.last_source_id
                WHERE (q.ticker_id,q.post_id,q.post_revision,q.version_id)=(p.ticker_id,p.post_id,p.revision,:version)
                ORDER BY s.obtained_at DESC,s.id DESC LIMIT 1)) """
        groups = conn.execute(current + """SELECT status,content_type,stance,count(*),sum(coalesce(matched,0))
            FROM posts GROUP BY status,content_type,stance""", params).fetchall()
        rows = conn.execute(current + """SELECT CAST(p.post_id AS TEXT) AS post_id,p.created_ms,p.author_user_id,
                   p.author_name,p.status,p.content_type,p.stance,p.reason,p.flags,p.updated_us,b.resolved_model
            FROM posts p LEFT JOIN xueqiu_sentiment_batches b ON b.id=p.batch_id WHERE p.matched
            ORDER BY p.created_ms DESC,p.post_id DESC LIMIT 50 OFFSET :offset""", params).fetchall()
    statuses, labels, kinds = Counter(), Counter(), Counter()
    matched = 0
    for status, kind, stance_code, count, matching in groups:
        statuses[status] += count
        matched += matching
        if kind:
            kinds[CONTENT_TYPES[kind-1]] += count
        if stance_code:
            labels[STANCES[stance_code-1]] += count
    details = []
    for row in rows:
        item = dict(row)
        uid = item.pop("author_user_id")
        item["post_url"] = f"https://www.xueqiu.com/{uid}/{item['post_id']}" if uid is not None else None
        item["stance"] = STANCES[item["stance"]-1] if item["stance"] else None
        item["content_type"] = CONTENT_TYPES[item["content_type"]-1] if item["content_type"] else None
        item["updated_at"] = decode_time(item.pop("updated_us"))
        details.append(item)
    return dict(day=day, ticker=ticker, coverage_complete=(covered == length), version=selected, versions=versions,
                start=first.isoformat() if first else None, covered_days=covered, total=sum(statuses.values()),
                analyzed=statuses["classified"], statuses=statuses, stances=labels, content_types=kinds,
                matched=matched, author_names=author_names, rows=details, next_offset=offset+50 if matched>offset+50 else None)
