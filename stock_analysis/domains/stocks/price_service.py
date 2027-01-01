"""Shared daily prices with checked immutable qfq generations and bounded leases."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from stock_analysis.infrastructure.network import create_data_session
from stock_analysis.domains.stocks.sources import fetch_price_history, price_history_interface
from stock_analysis.domains.stocks.source_parsers import price_equal
from stock_analysis.domains.stocks.identity import stock_identity
from stock_analysis.domains.stocks.fact_revisions import retain_previous
from stock_analysis.infrastructure.storage import Database, SyncKey, SyncResult, StorageError, utc_now
from stock_analysis.domains.stocks.stock_collection import begin_stock_batch, routed_stock_requests
from stock_analysis.domains.stocks.sync_support import audit_due, data_lock, digest, encoded, instrument_id, mark_failed, next_audit, recently_checked, recent_sync_failure, checked_today, sync_state, backup_before_update

SOURCE = "tencent"


COLLECTION_PARSER_VERSION = "tencent-ohlc-v2"
COLLECTION_DEFINITION_VERSION = "current-adjustment-v1"

class PriceVersionUnavailable(StorageError):
    pass


def active_adjusted_closes(conn, code, start, end):
    """Read the active qfq version's closes for a date range plus its preceding close."""
    exchange, code = stock_identity(code)
    return conn.execute("""WITH active AS (
        SELECT v.id FROM instruments i JOIN sync_state s ON s.instrument_id=i.id
        JOIN adjusted_price_versions v ON v.id=s.active_price_version_id AND v.instrument_id=i.id
        WHERE i.exchange=? AND i.code=? AND s.dataset='prices_adjusted'
          AND s.source=? AND s.adjustment='qfq' AND v.source=s.source
          AND v.adjustment=s.adjustment AND v.status='complete'
    ), previous AS (
        SELECT p.trade_date,p.close FROM active a JOIN adjusted_daily_prices p ON p.version_id=a.id
        WHERE p.trade_date<? ORDER BY p.trade_date DESC LIMIT 1
    )
    SELECT trade_date,close FROM previous UNION ALL
    SELECT p.trade_date,p.close FROM active a JOIN adjusted_daily_prices p ON p.version_id=a.id
    WHERE p.trade_date BETWEEN ? AND ? ORDER BY trade_date""",
    (exchange,code,SOURCE,start,start,end)).fetchall()


def _stored_price(row):
    raw = json.loads(row["raw_json"])
    values = dict(date=row["trade_date"], close=row["close"], raw=raw)
    if isinstance(raw, list) and len(raw) >= 6:
        values.update(open=float(raw[1]), high=float(raw[3]), low=float(raw[4]), volume=float(raw[5]))
    return values


class PriceService:
    def __init__(self, db: Database, *, fetcher=None, anchor_count=2):
        self.db, self.fetcher, self.anchor_count = db, fetcher or self._fetch, anchor_count

    @staticmethod
    def _fetch(code, adjustment, start, end):
        with create_data_session() as session:
            return fetch_price_history(code, session, "" if adjustment == "raw" else adjustment, start, end)

    def _scheduled_fetch(self, code, adjustment, start, end, batch_id, reason='incremental'):
        dataset = "prices_raw" if adjustment == "raw" else "prices_adjusted"
        from stock_analysis.collection.execution_context import current_execution, execution_context
        with execution_context(**{**(current_execution.get() or {"scope":{},"cancelled":lambda:False}), "request_reason":reason}):
            with routed_stock_requests(self.db, batch_id, "tencent", dataset):
                return self.fetcher(code, adjustment, start, end)

    def current_version(self, code):
        identity = instrument_id(self.db, code)
        if identity is None:
            return None
        return sync_state(self.db, SyncKey(identity, "prices_adjusted", SOURCE, "qfq")).get("active_price_version_id")

    def version_info(self, code, version):
        exchange, code = stock_identity(code)
        with self.db.connection() as conn:
            row = conn.execute("SELECT v.id,v.validated_at,v.coverage_start,v.coverage_end,v.source_basis "
                               "FROM adjusted_price_versions v JOIN instruments i ON i.id=v.instrument_id "
                               "WHERE v.id=? AND i.exchange=? AND i.code=? AND v.source=? AND v.status='complete'",
                               (version, exchange, code, SOURCE)).fetchone()
            return dict(row) if row else {}

    def read(self, code, adjustment="qfq", *, version=None, start="1990-01-01", end="9999-12-31", lease=True, exchange=None):
        _, code = stock_identity(code)
        identity = (instrument_id(self.db, code, exchange=exchange) if adjustment == "raw" and exchange is not None
                    else instrument_id(self.db, code))
        if identity is None:
            if version:
                raise PriceVersionUnavailable("前复权版本不存在，请重新加载价格")
            return []
        if adjustment == "raw":
            with self.db.connection() as conn:
                return [_stored_price(r) for r in conn.execute("SELECT * FROM raw_daily_prices WHERE "
                    "instrument_id=? AND source=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date", (identity, SOURCE, start, end))]
        if adjustment != "qfq":
            raise ValueError("不支持的价格口径")
        version = self.current_version(code) if version is None else version
        if not version:
            return []
        with self.db.connection(write=lease) as conn:
            meta = conn.execute("SELECT * FROM adjusted_price_versions WHERE id=? AND instrument_id=? "
                                "AND source=? AND adjustment='qfq' AND status='complete'", (version, identity, SOURCE)).fetchone()
            if not meta:
                raise PriceVersionUnavailable("前复权版本已过期，请重新获取价格上下文")
            if lease:
                conn.execute("INSERT INTO price_version_leases VALUES (?,?) ON CONFLICT(version_id) "
                             "DO UPDATE SET expires_at=excluded.expires_at",
                             (version, (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()))
            return [_stored_price(r) for r in conn.execute("SELECT * FROM adjusted_daily_prices WHERE version_id=? "
                                                           "AND trade_date BETWEEN ? AND ? ORDER BY trade_date", (version, start, end))]

    @staticmethod
    def _validate(rows, start, end):
        seen = set()
        for row in rows:
            day = date.fromisoformat(row["date"]).isoformat()
            if day in seen or not start <= day <= end:
                raise ValueError("价格候选日期重复或超出请求范围")
            if any(k not in row for k in ("open", "close", "high", "low", "volume", "raw")):
                raise ValueError("价格候选缺少完整来源字段")
            encoded(row)  # Reject NaN/infinite payloads before writing.
            seen.add(day)
        if not rows:
            raise ValueError("价格候选为空")
        if [r["date"] for r in rows] != sorted(seen):
            raise ValueError("价格候选未按交易日期排序")

    def ensure(self, code, adjustment="qfq", *, refresh=False, full=False, today=None):
        exchange, code = stock_identity(code)
        today = today or date.today()
        backup_before_update(self.db)
        requested_at = utc_now()
        with data_lock(self.db, "prices:" + adjustment, code):
            identity = self.db.ensure_instrument(code)
            key = SyncKey(identity, "prices_raw" if adjustment == "raw" else "prices_adjusted", SOURCE, adjustment)
            state = sync_state(self.db, key)
            prior_failure = recent_sync_failure(self.db, key)
            # A request queued behind the failed attempt shares that outcome.
            # A later explicit refresh may retry; automatic retries remain quiet.
            if prior_failure and (refresh or full) and prior_failure['finished_at'] < requested_at:
                prior_failure = None
            if prior_failure:
                message = f"价格更新失败，继续使用已有版本：{prior_failure['error']}"
                if state.get("data_status") == "data":
                    return dict(version=state.get("active_price_version_id"), warnings=[message], changed=False)
                raise ValueError(f"{code} {adjustment} 价格加载失败：{prior_failure['error']}")
            # A full audit already in flight satisfies followers, while a later
            # explicit full audit still runs even inside the ordinary cache TTL.
            if full and (state.get("succeeded_at") or "") >= requested_at:
                with self.db.connection() as conn:
                    prior = conn.execute("SELECT requested_start FROM sync_runs WHERE id=?",
                                         (state["last_success_run_id"],)).fetchone()
                if prior and prior[0] == "1990-01-01":
                    return dict(version=state.get("active_price_version_id"), warnings=[], changed=False)
            if not full and (recently_checked(state, 5) if refresh else
                             checked_today(state) and not audit_due(state, key.dataset)):
                return dict(version=state.get("active_price_version_id"), warnings=[], changed=False)
            old = self.read(code, adjustment, lease=False)
            old_by_day = {r["date"]: r for r in old}
            rebuild = full or not old or audit_due(state, key.dataset)
            start = "1990-01-01" if rebuild else old[max(0, len(old) - (30 if adjustment == "raw" else 20))]["date"]
            end = today.isoformat()
            run = self.db.start_sync(key, parser_version=COLLECTION_PARSER_VERSION, methodology_version=COLLECTION_DEFINITION_VERSION,
                                     trigger_reason="full_audit" if rebuild else "overlap_check",
                                     requested_start=start, requested_end=end)
            dataset = "prices_raw" if adjustment == "raw" else "prices_adjusted"
            batch_id = begin_stock_batch(self.db, run, "tencent", dataset, code, start=start, end=end,
                                         trigger="manual_full" if full else "manual_refresh" if refresh else "automatic",
                                         scope={"adjustment": adjustment, "mode": "full" if rebuild else "incremental",
                                                "source_interface": price_history_interface(exchange, adjustment)},
                                         parser_version=COLLECTION_PARSER_VERSION, definition_version=COLLECTION_DEFINITION_VERSION)
            try:
                rows = self._scheduled_fetch(code, adjustment, start, end, batch_id, 'historical_rebuild' if rebuild else 'incremental')
                self._validate(rows, start, end)
                if not rebuild:
                    overlap = [r for r in rows if r["date"] in old_by_day]
                    expected = {d for d in old_by_day if d >= start}
                    missing = expected - {r["date"] for r in rows}
                    if missing and adjustment == "raw":
                        rebuild = True
                        rows = self._scheduled_fetch(code, adjustment, "1990-01-01", end, batch_id, "historical_rebuild")
                        self._validate(rows, "1990-01-01", end)
                        with self.db.connection(write=True) as conn:
                            conn.execute("UPDATE sync_runs SET trigger_reason='historical_gap',requested_start='1990-01-01' WHERE id=?", (run,))
                    if adjustment == "qfq":
                        rebuild = bool(missing) or len(overlap) < min(20, len(old)) or any(not price_equal(r, old_by_day[r["date"]]) for r in overlap)
                        # Two older anchors cost one window request each, never a hidden full download.
                        anchors = [old[0], old[len(old) // 2]][:self.anchor_count] if len(old) > 40 else []
                        for anchor in anchors:
                            if rebuild:
                                break
                            sample = self._scheduled_fetch(code, adjustment, anchor["date"], anchor["date"], batch_id, "anchor_check")
                            self._validate(sample, anchor["date"], anchor["date"])
                            rebuild = len(sample) != 1 or not price_equal(anchor, sample[0])
                        if rebuild:
                            rows = self._scheduled_fetch(code, adjustment, "1990-01-01", end, batch_id, "historical_rebuild")
                            self._validate(rows, "1990-01-01", end)
                            with self.db.connection(write=True) as conn:
                                conn.execute("UPDATE sync_runs SET trigger_reason='historical_change',requested_start='1990-01-01' WHERE id=?", (run,))
                fresh = {r["date"]: r for r in rows}
                if rebuild and set(old_by_day) - set(fresh):
                    raise ValueError("完整价格重建遗漏已有历史")
                merged = fresh if rebuild else {**old_by_day, **fresh}
                ordered = [merged[d] for d in sorted(merged)]
                coverage = (ordered[0]["date"], ordered[-1]["date"], ordered[-1]["date"])
                next_full = (next_audit(key.dataset) if rebuild else state.get("next_full_audit_at")) if adjustment == "qfq" else None
                changed = bool(set(merged) != set(old_by_day) or any(
                    d in old_by_day and not price_equal(r, old_by_day[d]) for d, r in fresh.items()))
                warnings = []
                from stock_analysis.collection.publication_counts import counts, observe, published
                counters = counts(len(rows))
                fields = ('open','close','high','low','volume')
                for row in rows:
                    previous = old_by_day.get(row['date'])
                    old_values = tuple(previous.get(f) for f in fields) if previous else None
                    values = tuple(row.get(f) for f in fields)
                    # Incremental qfq generations copy existing dates unchanged;
                    # only a validated rebuild publishes revisions of old dates.
                    observe(counters,old_values,old_values if adjustment=='qfq' and previous and (not rebuild or not changed) else values)
                publication = published(counters)
                if exchange == 'hk':
                    name = next((row['security_name'] for row in reversed(rows) if row.get('security_name')), None)
                    if name:
                        self.db.ensure_instrument(code, name)
                if adjustment == "raw":
                    def write(conn):
                        if exchange == 'hk':
                            for row in rows:
                                prior = old_by_day.get(row['date'])
                                if prior and any(prior[field] != row[field] for field in fields):
                                    previous = conn.execute('SELECT run_id,obtained_at,raw_json FROM raw_daily_prices '
                                        'WHERE instrument_id=? AND source=? AND trade_date=?',
                                        (identity, SOURCE, row['date'])).fetchone()
                                    retain_previous(conn, row['date'], previous)
                        conn.executemany("INSERT INTO raw_daily_prices(instrument_id,source,trade_date,open,close,high,low,volume,"
                                         "raw_json,content_hash,obtained_at,run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                                         "ON CONFLICT(instrument_id,source,trade_date) DO UPDATE SET open=excluded.open,close=excluded.close,"
                                         "high=excluded.high,low=excluded.low,volume=excluded.volume,raw_json=excluded.raw_json,"
                                         "content_hash=excluded.content_hash,obtained_at=excluded.obtained_at,run_id=excluded.run_id",
                                         [(identity, SOURCE, r["date"], r["open"], r["close"], r["high"], r["low"], r["volume"],
                                           encoded(r["raw"]), digest(r["raw"]), utc_now(), run) for r in rows])
                    self.db.complete_sync(run, SyncResult(len(rows), *coverage, next_full_audit_at=next_full), write,
                                          collection_batch_id=batch_id,
                                          batch_result={"row_count": len(rows), "sync_run_id": run, "mode": "full" if rebuild else "incremental", **publication})
                    version = None
                elif not changed and old:
                    version = state["active_price_version_id"]
                    self.db.complete_sync(run, SyncResult(0, *coverage, active_price_version_id=version,
                                                         next_full_audit_at=next_full), lambda conn: None,
                                          collection_batch_id=batch_id,
                                          batch_result={"row_count": 0, "sync_run_id": run, "mode": "unchanged", **publication})
                else:
                    # Stage candidates; only the final validated state is published atomically.
                    with self.db.connection(write=True) as conn:
                        version = conn.execute("INSERT INTO adjusted_price_versions(instrument_id,source,adjustment,source_basis,status,"
                                               "coverage_start,coverage_end,row_count,created_at,run_id) "
                                               "VALUES (?,?,'qfq',?,'candidate',?,?,?,?,?)",
                                               (identity, SOURCE, "tencent-current-ohlc-verified-unadjusted"
                                                if any(r.get('source_basis')=='tencent-current-ohlc-verified-unadjusted' for r in rows)
                                                else "tencent-current-ohlc",
                                                coverage[0], coverage[1], len(ordered), utc_now(), run)).lastrowid
                        if not rebuild and old:
                            conn.execute("INSERT INTO adjusted_daily_prices SELECT ?,trade_date,close,raw_json "
                                         "FROM adjusted_daily_prices WHERE version_id=?", (version, state["active_price_version_id"]))
                            inserts = [r for r in rows if r["date"] not in old_by_day]
                        else:
                            inserts = ordered
                        conn.executemany("INSERT INTO adjusted_daily_prices VALUES (?,?,?,?)",
                                         [(version, r["date"], r["close"], encoded(r["raw"])) for r in inserts])
                    def publish(conn):
                        conn.execute("UPDATE adjusted_price_versions SET status='complete',validated_at=? WHERE id=?", (utc_now(), version))
                    self.db.complete_sync(run, SyncResult(len(rows), *coverage, active_price_version_id=version,
                                                         next_full_audit_at=next_full), publish,
                                          collection_batch_id=batch_id,
                                          batch_result={"row_count": len(rows), "sync_run_id": run, "mode": "full" if rebuild else "incremental", **publication})
                    try:
                        self.prune(code)
                    except Exception as exc:
                        warnings.append(f"新价格版本已提交，旧版本清理失败：{exc}")
                return dict(version=version, warnings=warnings, changed=changed)
            except Exception as exc:
                mark_failed(self.db, run, exc, collection_batch_id=batch_id)
                with self.db.connection(write=True) as conn:
                    conn.execute("DELETE FROM adjusted_price_versions WHERE run_id=? AND status='candidate'", (run,))
                if old:
                    return dict(version=state.get("active_price_version_id"), warnings=[f"价格更新失败，继续使用已有版本：{exc}"], changed=False)
                raise ValueError(f"{code} {adjustment} 价格加载失败：{exc}") from exc

    def prune(self, code):
        identity = instrument_id(self.db, code)
        with self.db.connection(write=True) as conn:
            versions = [r[0] for r in conn.execute("SELECT id FROM adjusted_price_versions WHERE instrument_id=? AND source=? "
                                                  "AND status='complete' ORDER BY id DESC", (identity, SOURCE))]
            for version in versions[2:]:
                conn.execute("DELETE FROM adjusted_price_versions WHERE id=? AND NOT EXISTS "
                             "(SELECT 1 FROM sync_state WHERE active_price_version_id=?) AND NOT EXISTS "
                             "(SELECT 1 FROM price_version_leases WHERE version_id=? AND expires_at>?)",
                             (version, version, version, utc_now()))


def month_closes(prices):
    months = {}
    for row in prices:
        months[row["date"][:7]] = dict(date=row["date"], close=row["close"])
    return [months[m] for m in sorted(months)]
