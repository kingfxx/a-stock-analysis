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
              sum(output_tokens) FROM xueqiu_sentiment_batches WHERE operation_id=?""", (ref,)).fetchone()
        latest = conn.execute("""SELECT error_code FROM xueqiu_sentiment_batches
            WHERE operation_id=? ORDER BY id DESC LIMIT 1""", (ref,)).fetchone()
        running, queued = counts.get("running",0), counts.get("queued",0)
        incomplete = any(counts.get(k,0) for k in ("failed","expired","cancelled"))
        if backfill:
            incomplete = incomplete or any(item["unverified"] or item["missing_text_days"] for item in backfill["stocks"])
        budget = scope.get("sentiment_budget")
        active = bool(running or (queued and run["status"] in ("running","complete","failed")
                                  and not run.get("cancel_requested")))
        if running:
            phase = "ai_running"
        elif not active:
            phase = "ai_partial" if incomplete or not model or (queued and run.get("cancel_requested")) else "complete"
        elif paused:
            phase = "ai_paused"
        elif budget is not None and used >= budget:
            phase = "ai_budget"
        else:
            phase = "ai_running" if counts.get("classified") else "ai_queued"
        run["sentiment"] = dict(model=model[0] if model else None, counts=counts, active=active,
            phase=phase, batch_count=batches[0], succeeded_batches=batches[1], input_tokens=batches[2],
            output_tokens=batches[3], last_error=latest[0] if latest else None,
            paused_until=decode_time(paused) if phase=="ai_paused" else None, budget=budget, submitted_today=used)
        if backfill is not None:
            run["sentiment"]["backfill"] = backfill
        if run["status"]=="complete":
            run["display_status"] = phase
            run["display_finished_at"] = None if active else max(
                (value for value in (run.get("finished_at"),decode_time(last_update)) if value),default=None)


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


def report(db, code, day, version=None, offset=0, *, content_type=None, stance=None):
    start = boundary(date.fromisoformat(day))
    ticker = symbol(code)
    if offset < 0 or offset > 100_000 or version is not None and version <= 0:
        raise ValueError("分析版本或偏移量无效")
    filters = {}
    for key, value, options in (("content_type", content_type, CONTENT_TYPES), ("stance", stance, STANCES)):
        if value is not None:
            if value not in options:
                raise ValueError("内容类型或立场筛选无效")
            filters[key] = options.index(value) + 1
    with db.connection() as conn:
        complete = bool(conn.execute("""SELECT 1 FROM xueqiu_coverage WHERE ticker=? AND day=?
                                      AND complete LIMIT 1""", (ticker, day)).fetchone())
        window = (ticker_id(ticker), start, start + DAY)
        versions = [dict(row) for row in conn.execute("""SELECT DISTINCT v.id,v.model,v.prompt_version,v.input_version,v.output_version
            FROM xueqiu_posts p JOIN xueqiu_post_sentiment r
            ON (p.ticker_id,p.post_id,p.revision)=(r.ticker_id,r.post_id,r.post_revision)
            JOIN xueqiu_sentiment_versions v ON v.id=r.version_id
            WHERE p.ticker_id=? AND p.created_ms>=? AND p.created_ms<? ORDER BY v.id DESC""", window)]
        selected = version or (versions[0]["id"] if versions else None)
        if version and not any(row["id"] == version for row in versions):
            raise ValueError("该窗口没有指定的分析版本")
        rows = conn.execute("""WITH current AS (
              SELECT p.post_id,p.ticker_id,p.revision,p.created_ms,p.author_user_id FROM xueqiu_posts p
              WHERE p.ticker_id=? AND p.created_ms>=? AND p.created_ms<? AND NOT EXISTS (
                SELECT 1 FROM xueqiu_posts later WHERE later.ticker_id=p.ticker_id AND later.post_id=p.post_id
                  AND later.revision>p.revision))
            SELECT CAST(p.post_id AS TEXT) AS post_id,p.created_ms,r.status,r.content_type,r.stance,r.reason,r.flags,
                   r.updated_us,b.resolved_model,p.author_user_id
            FROM current p LEFT JOIN xueqiu_post_sentiment r
              ON (r.ticker_id,r.post_id,r.post_revision,r.version_id)=(p.ticker_id,p.post_id,p.revision,?)
              AND r.input_sha256=(
                SELECT q.input_sha256 FROM xueqiu_post_sentiment q JOIN collection_sources s ON s.id=q.last_source_id
                WHERE (q.ticker_id,q.post_id,q.post_revision,q.version_id)=(p.ticker_id,p.post_id,p.revision,r.version_id)
                ORDER BY s.obtained_at DESC,s.id DESC LIMIT 1)
            LEFT JOIN xueqiu_sentiment_batches b ON b.id=r.batch_id
            ORDER BY p.created_ms DESC,p.post_id DESC""", (*window, selected)).fetchall()
    statuses = Counter(row["status"] or "not_queued" for row in rows)
    labels = Counter(STANCES[row["stance"]-1] for row in rows if row["stance"])
    kinds = Counter(CONTENT_TYPES[row["content_type"]-1] for row in rows if row["content_type"])
    matches = [row for row in rows if all(row[key] == value for key, value in filters.items())] if filters else rows
    details = []
    for row in matches[offset:offset+50]:
        item = dict(row)
        uid = item.pop("author_user_id")
        item["post_url"] = f"https://www.xueqiu.com/{uid}/{item['post_id']}" if uid is not None else None
        item["stance"] = STANCES[item["stance"]-1] if item["stance"] else None
        item["content_type"] = CONTENT_TYPES[item["content_type"]-1] if item["content_type"] else None
        item["status"] = item["status"] or "not_queued"
        item["updated_at"] = decode_time(item.pop("updated_us"))
        details.append(item)
    return dict(day=day, ticker=ticker, coverage_complete=complete, version=selected, versions=versions,
                total=len(rows), analyzed=statuses["classified"], statuses=statuses, stances=labels,
                content_types=kinds, matched=len(matches), rows=details,
                next_offset=offset+50 if len(matches)>offset+50 else None)
