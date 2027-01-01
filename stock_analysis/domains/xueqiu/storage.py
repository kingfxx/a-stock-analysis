from datetime import timedelta
import sqlite3

from stock_analysis.infrastructure.storage import utc_now
from stock_analysis.collection.publication_counts import counts, observe
from .codec import KINDS, encode_time, ticker_id
from .parser import boundary, DAY


def selected_rankings(conn, day=None, *, manual=True):
    # Pick one whole snapshot per day, never mix rows across different captures.
    return conn.execute("""
        WITH candidates AS (
            SELECT r.source_id, row_number() OVER (
                PARTITION BY r.day ORDER BY r.official DESC,r.obtained_at,r.source_id
            ) AS priority
            FROM xueqiu_rankings r JOIN collection_batches b ON b.id=r.batch_id
            WHERE r.rank=1 AND (? IS NULL OR r.day=?)
              AND (r.official=1 OR (? AND b.trigger_type='manual' AND b.dataset='xueqiu.ranking'))
        )
        SELECT r.* FROM candidates c JOIN xueqiu_rankings r USING(source_id)
        WHERE c.priority=1 ORDER BY r.day,r.rank
    """,(day,day,manual))


def frozen(conn, day, *, manual=False):
    return [r["ticker"] for r in selected_rankings(conn,day.isoformat(),manual=manual) if r["rank"]<=3]


def save_rank(conn, day, acquired, names, source, batch):
    delay = acquired.timestamp() * 1000 - boundary(day) - DAY
    official = 0 <= delay < 900000 and not frozen(conn, day)
    conn.executemany("INSERT INTO xueqiu_rankings VALUES(?,?,?,?,?,?,?,?)", [
        (day.isoformat(), i, ticker, name, official, acquired.isoformat(), source, batch)
        for i, (ticker, name) in enumerate(names.items(), 1)])
    return official


def publish(conn, ticker, day, batch, followed, records, oldest, newest, version, reason=None, *, sentiment=None):
    start = boundary(day)
    stamp = utc_now()
    totals = counts(0)
    if not reason:
        if oldest is None or newest is None or oldest > newest or oldest >= start:
            raise ValueError("缺少左界证据")
        code = ticker_id(ticker)
        updated = encode_time(stamp)
        key = conn.execute("SELECT id FROM xueqiu_author_keys WHERE version=?", (version,)).fetchone()
        key_id = key[0] if key else conn.execute(
            "INSERT INTO xueqiu_author_keys(version,updated_at) VALUES(?,?)", (version, stamp)).lastrowid
        captured = []
        for p, sid in records:
            if not start <= p.created < start + DAY:
                continue
            last = conn.execute("""SELECT revision,created_ms,author,key_id,kind,original_id
                FROM xueqiu_posts WHERE ticker_id=? AND post_id=? ORDER BY revision DESC LIMIT 1""",
                (code, p.id)).fetchone()
            fact = (p.created, p.author, key_id, KINDS[p.kind], p.original)
            totals["returned"] += 1
            observe(totals, tuple(last)[1:] if last else None, fact)
            revision = last[0] if last else 0
            if not last or tuple(last)[1:] != fact:
                revision += 1
                conn.execute("INSERT INTO xueqiu_posts VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (code, p.id, revision, *fact, sid, batch, updated))
            if sentiment and p.id in sentiment[2]:
                captured.append((p.id, revision, sid, sentiment[2][p.id]))
        if captured:
            from .sentiment_storage import stage
            conn.execute("SAVEPOINT xq_sentiment")
            try:
                stage(conn, code, sentiment[0], sentiment[1], captured, updated, only_missing=sentiment[3])
            except (sqlite3.IntegrityError, ValueError) as exc:
                conn.execute("ROLLBACK TO xq_sentiment")
                totals["sentiment_error"] = type(exc).__name__
            finally:
                conn.execute("RELEASE xq_sentiment")
    conn.execute("INSERT INTO xueqiu_coverage VALUES(?,?,?,?,?,?,?,?,?)",
                 (ticker, day.isoformat(), batch, not reason, followed, oldest, newest, reason, stamp))
    return totals


def missing_since(conn, ticker, day):
    # A completed daily window alone does not prove that first backfill finished.
    initialized = conn.execute("""SELECT 1 FROM xueqiu_coverage c JOIN collection_batches b ON b.id=c.batch_id
        WHERE c.ticker=? AND c.followed AND b.dataset='xueqiu.history' AND b.status='complete'
        AND (b.coverage_status='complete' OR c.reason='达到可见页上限') LIMIT 1""",(ticker,)).fetchone()
    if not initialized:
        return None
    row = conn.execute("""SELECT max(day) FROM xueqiu_coverage
        WHERE ticker=? AND complete AND followed AND day<?""", (ticker, day.isoformat())).fetchone()
    if not row[0]:
        return None
    return type(day).fromisoformat(row[0]) + timedelta(days=1)
