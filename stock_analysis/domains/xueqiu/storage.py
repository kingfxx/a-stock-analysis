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


def save_author_profiles(conn, authors):
    conn.executemany("""INSERT INTO xueqiu_author_profiles(user_id,screen_name,source_id) VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET screen_name=excluded.screen_name,source_id=excluded.source_id
        WHERE excluded.source_id > xueqiu_author_profiles.source_id""", authors)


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
        authors = {}
        for p, sid in records:
            if not start <= p.created < start + DAY:
                continue
            last = conn.execute("""SELECT revision,created_ms,author,key_id,kind,original_id,
                author_user_id,coalesce(link_source_id,source_id) AS author_source
                FROM xueqiu_posts WHERE ticker_id=? AND post_id=? ORDER BY revision DESC LIMIT 1""",
                (code, p.id)).fetchone()
            fact = (p.created, p.author, key_id, KINDS[p.kind], p.original)
            previous_fact = tuple(last)[1:6] if last else None
            totals["returned"] += 1
            observe(totals, previous_fact, fact)
            revision = last[0] if last else 0
            if previous_fact != fact:
                revision += 1
                uid, link_source = p.author_user_id, None
                if uid is None and last and last["author_user_id"] is not None:
                    uid, link_source = last["author_user_id"], last["author_source"]
                conn.execute("""INSERT INTO xueqiu_posts
                    (ticker_id,post_id,revision,created_ms,author,key_id,kind,original_id,source_id,batch_id,
                     updated_us,author_user_id,link_source_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (code, p.id, revision, *fact, sid, batch, updated, uid, link_source))
            elif last["author_user_id"] is None and p.author_user_id is not None:
                conn.execute("""UPDATE xueqiu_posts SET author_user_id=?,link_source_id=?
                    WHERE (ticker_id,post_id,revision)=(?,?,?)""",
                    (p.author_user_id, sid, code, p.id, revision))
            if sentiment and p.id in sentiment[2]:
                captured.append((p.id, revision, sid, sentiment[2][p.id]))
            if p.author_user_id and p.author_screen_name and sid > authors.get(p.author_user_id, (None,0))[1]:
                authors[p.author_user_id] = (p.author_screen_name,sid)
        if authors:
            save_author_profiles(conn, ((uid,name,sid) for uid,(name,sid) in authors.items()))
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


def missing_post_links(conn, ticker, first, last):
    start = boundary(first)
    rows = conn.execute("""SELECT (p.created_ms-?)/86400000,p.post_id FROM xueqiu_posts p
        WHERE p.ticker_id=? AND p.created_ms>=? AND p.created_ms<?
        AND NOT EXISTS (SELECT 1 FROM xueqiu_author_profiles a WHERE a.user_id=p.author_user_id)
        AND NOT EXISTS (SELECT 1 FROM xueqiu_posts newer WHERE
            (newer.ticker_id,newer.post_id)=(p.ticker_id,p.post_id) AND newer.revision>p.revision)
        AND EXISTS (SELECT 1 FROM xueqiu_post_sentiment r WHERE
            (r.ticker_id,r.post_id,r.post_revision)=(p.ticker_id,p.post_id,p.revision) AND r.status='classified')""",
        (start,ticker_id(ticker),start,boundary(last)+DAY))
    targets = {}
    for offset, post_id in rows:
        targets.setdefault(first+timedelta(days=offset),set()).add(post_id)
    return targets


def fill_post_links(conn, ticker, day, records, targets):
    code, start = ticker_id(ticker), boundary(day)
    returned = 0
    for post, source in records:
        if post.id not in targets or not start <= post.created < start+DAY:
            continue
        returned += 1
        if post.author_user_id is None:
            continue
        match = conn.execute("""SELECT p.author_user_id FROM xueqiu_posts p
            WHERE p.ticker_id=? AND p.post_id=? AND p.created_ms=?
              AND (p.author IS NULL OR p.author=?) AND (p.author_user_id IS NULL OR p.author_user_id=?)
              AND NOT EXISTS (SELECT 1 FROM xueqiu_posts newer WHERE
                (newer.ticker_id,newer.post_id)=(p.ticker_id,p.post_id) AND newer.revision>p.revision)
              AND EXISTS (SELECT 1 FROM xueqiu_post_sentiment r WHERE
                (r.ticker_id,r.post_id,r.post_revision)=(p.ticker_id,p.post_id,p.revision) AND r.status='classified')""",
            (code,post.id,post.created,post.author,post.author_user_id)).fetchone()
        if match is None:
            continue
        if match[0] is None:
            conn.execute("""UPDATE xueqiu_posts SET author_user_id=?,link_source_id=?
                WHERE ticker_id=? AND post_id=? AND created_ms=? AND author_user_id IS NULL
                AND revision=(SELECT max(revision) FROM xueqiu_posts WHERE ticker_id=? AND post_id=?)""",
                (post.author_user_id,source,code,post.id,post.created,code,post.id))
        if post.author_screen_name:
            save_author_profiles(conn, [(post.author_user_id,post.author_screen_name,source)])
    return returned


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
