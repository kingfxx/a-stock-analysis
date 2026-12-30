"""Convert schema 67 within the caller's migration transaction."""
from stock_analysis.infrastructure.storage import utc_now
from .codec import KINDS, encode_time, ticker_id


def migrate(conn):
    conn.execute("""INSERT INTO xueqiu_author_keys(version,updated_at)
                    SELECT DISTINCT key_version,? FROM xueqiu_posts_legacy""", (utc_now(),))
    keys = dict(conn.execute("SELECT version,id FROM xueqiu_author_keys"))

    def rows():
        for ticker, post, rev, created, author, version, kind, original, source, batch, stamp in conn.execute(
                "SELECT * FROM xueqiu_posts_legacy"):
            digest = None if author is None else bytes.fromhex(author)
            if digest is not None and digest.hex() != author:
                raise ValueError("Noncanonical author digest")
            yield (ticker_id(ticker), post, rev, created, digest, keys[version], KINDS[kind],
                   original, source, batch, encode_time(stamp))

    inserted = conn.executemany("INSERT INTO xueqiu_posts VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows())
    if inserted.rowcount != conn.execute("SELECT count(*) FROM xueqiu_posts_legacy").fetchone()[0]:
        raise ValueError("Incomplete Xueqiu post migration")
    conn.execute("DROP TABLE xueqiu_posts_legacy")
