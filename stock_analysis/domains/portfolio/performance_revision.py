"""Reuse the combined all-security performance result while its local inputs stay unchanged."""

from datetime import datetime, time
from hashlib import sha256
from threading import Lock
from uuid import uuid4
from zoneinfo import ZoneInfo

from stock_analysis.domains.portfolio.performance_read import COMBINED_ACCOUNT, SECURITY_TYPES
from stock_analysis.infrastructure.idle_cache import IdleCache


class PerformanceRevision:
    def __init__(self, db, *, clock=None):
        self._db = db
        self._lock = Lock()
        self._epoch = uuid4().hex
        self._cache = IdleCache(clock=clock)

    def stamp(self, account, types, *, now=None):
        now = now or datetime.now(ZoneInfo('Asia/Shanghai'))
        session = (now.time() >= time(15), now.time() >= time(16, 15))
        with self._db.connection() as conn:
            revisions = conn.execute("""
                SELECT p.revision,i.revision FROM portfolio_performance_revision p
                JOIN index_read_revisions i ON i.scope='indices' WHERE p.id=1
            """).fetchone()
        key = (self._epoch, tuple(revisions), now.date().isoformat(), session, account, tuple(sorted(types)))
        return sha256(repr(key).encode()).hexdigest()

    def read(self, account, types, known, load):
        if account != COMBINED_ACCOUNT or set(types) != set(SECURITY_TYPES):
            stamp = self.stamp(account, types)
            if stamp == known:
                return {'unchanged': True}
            return {**load(), 'revision': stamp}
        with self._lock:
            stamp = self.stamp(account, types)
            self._cache.expire()
            cached = self._cache[stamp] if stamp in self._cache else None
            if stamp == known:
                return {'unchanged': True}
            if cached is None:
                result = {**load(), 'revision': stamp}
                self._cache.clear()
                self._cache[stamp] = result
                return result
            return cached

    def expire_idle(self):
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            return len(self._cache.expire())
        finally:
            self._lock.release()
