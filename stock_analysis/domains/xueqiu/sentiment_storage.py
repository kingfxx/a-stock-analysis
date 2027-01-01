from datetime import datetime
import json
from uuid import uuid4

from stock_analysis.infrastructure.storage import utc_now
from .codec import encode_time, ticker_id
from .parser import boundary, closed_day, DAY, ZONE
from .sentiment_parser import VERSIONS


KEY = "ticker_id,post_id,post_revision,version_id,input_sha256"
MATCH = "(" + KEY + ")=(?,?,?,?,?)"
RETENTION_US = 7 * DAY * 1000
DEFAULT_BATCH_SIZE = 16
MAX_BATCH_SIZE = 64
BATCH_BYTES = 128000


def missing_input_days(conn, ticker, days, covered):
    """Find previously uncaptured posts without scheduling a model-version backfill."""
    code = ticker_id(ticker)
    missing = set()
    for day in days:
        start = boundary(day)
        if day not in covered or conn.execute("""SELECT 1 FROM xueqiu_posts p
            WHERE p.ticker_id=? AND p.created_ms>=? AND p.created_ms<?
              AND NOT EXISTS (SELECT 1 FROM xueqiu_posts later
                WHERE (later.ticker_id,later.post_id)=(p.ticker_id,p.post_id) AND later.revision>p.revision)
              AND NOT EXISTS (SELECT 1 FROM xueqiu_post_sentiment s
                WHERE (s.ticker_id,s.post_id,s.post_revision)=(p.ticker_id,p.post_id,p.revision))
            LIMIT 1""", (code,start,start+DAY)).fetchone():
            missing.add(day)
    return missing


def clock():
    return encode_time(utc_now())


def model_version(conn):
    setting = conn.execute("SELECT model FROM ai_analysis_preferences WHERE id=1").fetchone()
    if not setting or not setting[0]:
        return None
    values = (setting[0], *VERSIONS)
    conn.execute("INSERT INTO xueqiu_sentiment_versions(model,prompt_version,input_version,output_version,created_us) "
                 "VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING", (*values, clock()))
    return conn.execute("SELECT id FROM xueqiu_sentiment_versions WHERE "
                        "(model,prompt_version,input_version,output_version)=(?,?,?,?)", values).fetchone()[0]


def stage(conn, code, ref, version, captured, updated, *, only_missing=False):
    """The caller has validated the complete source day and published its post facts."""
    for post_id, revision, sid, item in captured:
        if only_missing and conn.execute("""SELECT 1 FROM xueqiu_post_sentiment
            WHERE (ticker_id,post_id,post_revision)=(?,?,?) LIMIT 1""", (code,post_id,revision)).fetchone():
            continue
        key = (code, post_id, revision, version, item.digest)
        status = "queued" if item.body else "no_text"
        inserted = conn.execute(f"""INSERT INTO xueqiu_post_sentiment({KEY},first_source_id,last_source_id,status,flags,updated_us)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""", (*key, sid, sid, status, item.flags, updated)).rowcount
        if inserted and item.body:
            conn.execute(f"""INSERT INTO xueqiu_sentiment_inputs
                ({KEY},operation_id,body,quoted_text,queued_us,ready_us,expires_us)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (*key, ref, item.body, item.quote or None, updated, updated, updated + RETENTION_US))
        if not inserted:
            conn.execute(f"""UPDATE xueqiu_post_sentiment SET last_source_id=?,updated_us=?
                WHERE {MATCH} AND
                (SELECT obtained_at,id FROM collection_sources WHERE id=?)>
                (SELECT obtained_at,id FROM collection_sources WHERE id=last_source_id)""",
                (sid, updated, *key, sid))


def _key(row):
    return tuple(row[column] for column in KEY.split(","))


def expire(db, now=None):
    now = clock() if now is None else now
    with db.connection() as conn:
        if not _expired(conn, now):
            return 0
    with db.connection(write=True) as conn:
        rows = _expired(conn, now)
        for row in rows:
            key = _key(row)
            conn.execute(f"UPDATE xueqiu_post_sentiment SET status='expired',updated_us=? WHERE {MATCH}", (now, *key))
            conn.execute(f"DELETE FROM xueqiu_sentiment_inputs WHERE {MATCH}", key)
    return len(rows)


def _expired(conn, now):
    return conn.execute(f"""SELECT q.* FROM xueqiu_sentiment_inputs q
         JOIN xueqiu_post_sentiment r USING({KEY})
         WHERE q.expires_us<=? AND r.status<>'running' ORDER BY q.expires_us LIMIT 500""", (now,)).fetchall()


# The queue and complete stock window are committed in the same publication transaction.
_ELIGIBLE = f"""FROM xueqiu_sentiment_inputs q
    JOIN xueqiu_post_sentiment r USING({KEY})
    JOIN collection_operations o ON o.operation_id=q.operation_id
    WHERE r.status='queued' AND q.ready_us<=? AND q.expires_us>? AND q.attempt_count<3
    AND o.status IN ('running','complete','failed') AND NOT o.cancel_requested
    AND json_extract(o.scope_json,'$.sentiment_budget')>?"""


def _budget_floor():
    return (boundary(closed_day(datetime.now(ZONE))) + DAY) * 1000


def _submitted(conn, floor):
    return conn.execute("SELECT coalesce(sum(item_count),0) FROM xueqiu_sentiment_batches WHERE started_us>=?",
                        (floor,)).fetchone()[0]


def ready(db):
    now = clock()
    with db.connection() as conn:
        return (not conn.execute("SELECT 1 FROM xueqiu_sentiment_batches WHERE pause_until_us>? LIMIT 1", (now,)).fetchone()
                and conn.execute("SELECT 1 " + _ELIGIBLE + " LIMIT 1",
                                 (now,now,_submitted(conn,_budget_floor()))).fetchone() is not None)


def claim(db, now=None, floor=None):
    now = clock() if now is None else now
    floor = _budget_floor() if floor is None else floor
    with db.connection(write=True) as conn:
        if conn.execute("""SELECT 1 FROM xueqiu_sentiment_batches
                            WHERE status='running' OR pause_until_us>? LIMIT 1""", (now,)).fetchone():
            return None
        used = _submitted(conn,floor)
        first = conn.execute("SELECT q.operation_id,q.version_id,o.scope_json " + _ELIGIBLE +
                             " ORDER BY q.ready_us,q.ticker_id,q.post_id LIMIT 1", (now, now, used)).fetchone()
        if not first:
            return None
        operation, version, scope = first
        settings = json.loads(scope)
        budget = settings["sentiment_budget"]
        limit = min(settings.get("sentiment_batch_size",DEFAULT_BATCH_SIZE), budget - used)
        if limit <= 0:
            return None
        candidates = conn.execute("SELECT q.*,r.flags " + _ELIGIBLE +
            " AND q.operation_id=? AND q.version_id=? ORDER BY q.ready_us,q.ticker_id,q.post_id LIMIT ?",
            (now, now, used, operation, version, limit)).fetchall()
        rows, size = [], 0
        for row in candidates:
            size += len(row["body"].encode()) + len((row["quoted_text"] or "").encode())
            if rows and size > BATCH_BYTES:
                break
            rows.append(row)
        request_key = "xq-" + uuid4().hex
        batch = conn.execute("""INSERT INTO xueqiu_sentiment_batches
            (version_id,operation_id,request_key,item_count,started_us,status) VALUES(?,?,?,?,?,'running')""",
            (version, operation, request_key, len(rows), now)).lastrowid
        for row in rows:
            key = _key(row)
            conn.execute(f"UPDATE xueqiu_post_sentiment SET batch_id=?,status='running',updated_us=? WHERE {MATCH}",
                         (batch, now, *key))
            conn.execute(f"UPDATE xueqiu_sentiment_inputs SET attempt_count=attempt_count+1 WHERE {MATCH}", key)
        model = conn.execute("SELECT model FROM xueqiu_sentiment_versions WHERE id=?", (version,)).fetchone()[0]
        return batch, request_key, model, rows


def completed(db, batch, rows, results, output, now=None):
    now = clock() if now is None else now
    usage = output.get("usage") or {}
    with db.connection(write=True) as conn:
        conn.execute("""UPDATE xueqiu_sentiment_batches SET status='succeeded',finished_us=?,resolved_model=?,
                      response_id=?,input_tokens=?,output_tokens=? WHERE id=? AND status='running'""",
                     (now, output.get("model"), output.get("response_id"), usage.get("input_tokens"),
                      usage.get("output_tokens"), batch))
        for i, row in enumerate(rows, 1):
            key = _key(row)
            changed = conn.execute(f"""UPDATE xueqiu_post_sentiment SET status='classified',content_type=?,
                stance=?,reason=?,updated_us=? WHERE {MATCH} AND batch_id=? AND status='running'""",
                (*results[i], now, *key, batch)).rowcount
            if not changed:
                raise ValueError("分类批次已失去领取状态")
            conn.execute(f"DELETE FROM xueqiu_sentiment_inputs WHERE {MATCH}", key)


def failed(db, batch, error, *, retry_at=None, pause_until=None, state="failed", output=None, now=None):
    now = clock() if now is None else now
    output = output or {}
    usage = output.get("usage") or {}
    with db.connection(write=True) as conn:
        conn.execute("""UPDATE xueqiu_sentiment_batches SET status=?,error_code=?,finished_us=?,pause_until_us=?,
            response_id=?,resolved_model=?,input_tokens=?,output_tokens=? WHERE id=? AND status='running'""",
            (state, error, now, pause_until, output.get("response_id"), output.get("model"),
             usage.get("input_tokens"), usage.get("output_tokens"), batch))
        for row in conn.execute(f"""SELECT q.* FROM xueqiu_sentiment_inputs q
                JOIN xueqiu_post_sentiment r USING({KEY})
                WHERE r.batch_id=? AND r.status='running'""", (batch,)).fetchall():
            key = _key(row)
            status = "queued" if retry_at and row["attempt_count"] < 3 else state
            if status == "interrupted":
                status = "failed"
            conn.execute(f"UPDATE xueqiu_post_sentiment SET status=?,updated_us=? WHERE {MATCH}", (status, now, *key))
            if status == "queued":
                conn.execute(f"UPDATE xueqiu_sentiment_inputs SET ready_us=? WHERE {MATCH}", (retry_at, *key))


def recover(db):
    with db.connection() as conn:
        batches = [r[0] for r in conn.execute("SELECT id FROM xueqiu_sentiment_batches WHERE status='running'")]
    for batch in batches:
        failed(db, batch, "interrupted", retry_at=clock() + 120_000_000, state="interrupted")
    expire(db)


def resume(db):
    now = clock()
    with db.connection(write=True) as conn:
        ref = conn.execute(f"""SELECT q.operation_id FROM xueqiu_sentiment_inputs q
            JOIN xueqiu_post_sentiment r USING({KEY})
            JOIN collection_operations o ON o.operation_id=q.operation_id
            WHERE r.status='failed' AND q.expires_us>? AND NOT o.cancel_requested
            ORDER BY q.queued_us DESC LIMIT 1""", (now,)).fetchone()
        if not ref:
            raise ValueError("暂无可续跑的失败分类")
        rows = conn.execute(f"""SELECT q.* FROM xueqiu_sentiment_inputs q
            JOIN xueqiu_post_sentiment r USING({KEY})
            WHERE q.operation_id=? AND q.expires_us>? AND r.status='failed'""", (ref[0], now)).fetchall()
        for row in rows:
            key = _key(row)
            conn.execute(f"UPDATE xueqiu_post_sentiment SET status='queued',updated_us=? WHERE {MATCH}", (now, *key))
            conn.execute(f"UPDATE xueqiu_sentiment_inputs SET ready_us=?,attempt_count=0 WHERE {MATCH}", (now, *key))
    return dict(operation_ref=ref[0], status="queued", queued=len(rows))
