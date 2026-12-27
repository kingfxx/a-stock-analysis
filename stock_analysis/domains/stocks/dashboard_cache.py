"""Bound serialized stock charts independently of live library and task state."""
from hashlib import sha256
import json
from threading import Lock

from stock_analysis.infrastructure.idle_cache import IdleCache


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def signature(*facts):
    return sha256(encode(facts)).hexdigest()


class DashboardCache:
    def __init__(self, *, clock=None, stocks=10, budget=32 * 1024 * 1024):
        self.entries = IdleCache(clock=clock)
        self.stocks = stocks
        self.budget = budget
        self.size = 0
        self.lock = Lock()

    def clear(self):
        with self.lock:
            self.entries.clear()
            self.size = 0

    def _expire(self):
        removed = self.entries.expire()
        for _, parts in removed:
            self.size -= sum(len(body) for _, body in parts.values())
        return len(removed)

    def expire_idle(self):
        with self.lock:
            return self._expire()

    def render(self, code, part, stamp, build):
        with self.lock:
            self._expire()
            if code in self.entries:
                self.entries.move_to_end(code)
                cached = self.entries[code].get(part)
                if cached and cached[0] == stamp:
                    return cached[1]
        # Never serialize unrelated requests behind a slow chart calculation.
        body = encode(build())
        if len(body) > self.budget:
            return body
        with self.lock:
            self._expire()
            if code not in self.entries:
                self.entries[code] = {}
            parts = self.entries[code]
            self.entries.move_to_end(code)
            if part in parts:
                self.size -= len(parts[part][1])
            parts[part] = (stamp, body)
            self.size += len(body)
            while len(self.entries) > self.stocks or self.size > self.budget:
                _, removed = self.entries.popitem(last=False)
                self.size -= sum(len(item) for _, item in removed.values())
        return body
