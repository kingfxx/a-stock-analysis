"""SQLite foundations; no source requests or dashboard business migration here.

Connections belong to their calling thread and close at context exit. Source work
and validation happen before complete_sync's short atomic write transaction.
"""

from __future__ import annotations

from stock_analysis.paths import PROJECT_ROOT
from stock_analysis.infrastructure.startup_timing import checkpoint
import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from uuid import uuid4
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, RLock
from typing import Callable, Iterator

from stock_analysis.domains.financials.financial_storage import compress_json, financial_row, migrate_financial_json
from stock_analysis.domains.stocks.identity import stock_identity

DEFAULT_DATABASE = PROJECT_ROOT / "data" / "stock_analysis.sqlite3"
APPLICATION_ID = 0x4153544B  # ASTK; refuse an unrelated SQLite file.
AUTOMATIC_BACKUP_KEEP = 3
_WRITE_LOCKS_GUARD = Lock()
_WRITE_LOCKS: dict[str, RLock] = {}
MIGRATIONS = ((1, "001_initial.sql"), (2, "002_shared_data.sql"), (3, "003_p4_facts.sql"),
              (4, "004_financing_compact.sql"), (5, "005_stock_library.sql"), (6, "006_stock_member_order.sql"),
              (7, "007_ai_assessments.sql"), (8, "008_checklists.sql"), (9, "009_sw_industries.sql"),
              (10, "010_sw_quarter_updates.sql"), (11, "011_sw_financial_extensions.sql"),
              (12, "012_sw_financial_provenance.sql"), (13, "013_sw_cap_provenance.sql"),
              (14, "014_sw_listing_dates.sql"), (15, "015_stock_unfollowed.sql"),
              (16, "016_stock_cleanup.sql"), (17, "017_sw_performance.sql"),
              (18, "018_market_financial_statements.sql"),
              (19, "019_market_financial_performance.sql"),
              (20, "020_industry_financial_view.sql"),
              (21, "021_market_quarterly_prices.sql"),
              (22, "022_industry_bps.sql"),
              (23, "023_collection_metadata.sql"),
              (24, "024_index_valuations.sql"),
              (25, "025_index_valuation_series.sql"),
              (26, "026_index_read_revisions.sql"),
              (27, "027_index_prices.sql"),
              (28, "028_index_price_read_revisions.sql"),
              (29, "029_market_trade_snapshot.sql"),
              (30, "030_composite_market_cap.sql"),
              (31, "031_suspended_market_cap.sql"),
              (32, "032_financial_public_sources.sql"),
              (33, "033_stock_announcement_metadata.sql"),
              (34, "034_business_segments.sql"),
              (35, "035_financial_json_compression.sql"),
              (36, "036_market_congestion.sql"), (37, "037_index_price_market_fields.sql"),
              (38, "038_compact_index_prices.sql"), (39, "039_sovereign_yields.sql"), (40, "040_collection_management.sql"),
              (41, "041_shipping_research.sql"), (42, "042_collection_rate_limits.sql"),
              (43, "043_stock_collection_management.sql"), (44, "044_collection_control.sql"), (45, "045_stock_group_batches.sql"),
              (46, "046_shipping_route_view.sql"), (47, "047_source_archive_members.sql"),
              (48, "048_snapshot_correction_source.sql"), (49, "049_stock_search.sql"),
              (50, "050_aluminum_forecast.sql"), (51, "051_portfolio.sql"),
              (52, "052_portfolio_display_fields.sql"),
              (53, "053_portfolio_historical_closes.sql"), (54, "054_etf_collection.sql"),
              (55, "055_portfolio_revaluation_snapshots.sql"),
              (56, "056_stock_market_identity.sql"),
              (57, "057_hk_announcement_and_dividend.sql"),
              (58, "058_hk_business_segment_source.sql"),
              (59, "059_stock_fact_revisions.sql"),
              (60, "060_portfolio_revaluation_version_ids.sql"),
              (61, "061_portfolio_reference_revision.sql"),
              (62, "062_aluminum_forecast_security.sql"),
              (63, "063_market_trading_calendar.sql"),
              (64, "064_portfolio_performance_revision.sql"),
              (65, "065_stock_sync_operation.sql"), (66, "066_etf_daily.sql"),
              (67, "067_xueqiu.sql"), (68, "068_xueqiu_compact.sql"), (69, "069_xueqiu_sentiment.sql"),
              (70, "070_xueqiu_sentiment_batch_limit.sql"), (71, "071_xueqiu_sentiment_batch_limit.sql"),
              (72, "072_xueqiu_post_links.sql"), (73, "073_xueqiu_author_profiles.sql"))


class StorageError(RuntimeError):
    pass


class StaleSyncError(StorageError):
    """Another run committed after this run read its base revision."""


def _database_write_lock(path: Path) -> RLock:
    key = str(path.resolve())
    with _WRITE_LOCKS_GUARD:
        return _WRITE_LOCKS.setdefault(key, RLock())


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def wal_is_supported(version: tuple[int, ...]) -> bool:
    """Versions containing SQLite's documented WAL-reset fix, not just WAL support."""
    return (version >= (3, 51, 3) or (3, 50, 7) <= version < (3, 51, 0)
            or (3, 44, 6) <= version < (3, 45, 0))


def choose_journal_mode(requested: str, version: tuple[int, ...]) -> str:
    if requested not in {"auto", "delete", "wal"}:
        raise ValueError("journal_mode must be auto, delete or wal")
    if requested == "wal" and not wal_is_supported(version):
        raise StorageError(f"SQLite {'.'.join(map(str, version))} lacks the known WAL-reset fix; use delete")
    return "wal" if requested == "wal" or requested == "auto" and wal_is_supported(version) else "delete"


def _sql_statements(text: str) -> Iterator[str]:
    """Unlike executescript, preserve the caller's transaction including DDL."""
    statement = ""
    for line in text.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
    if statement.strip():
        raise StorageError("Incomplete migration SQL")


def _migration_files():
    directory = Path(__file__).with_name("migrations")
    for version, name in MIGRATIONS:
        # Universal newlines make checksums portable across Git's LF/CRLF checkouts.
        sql = (directory / name).read_text(encoding="utf-8")
        yield version, name, hashlib.sha256(sql.encode("utf-8")).hexdigest(), sql


def migration_history():
    return [(version, name, checksum) for version, name, checksum, _ in _migration_files()]


def _day(value: str | None):
    if value is not None and date.fromisoformat(value).isoformat() != value:
        raise ValueError("Dates must be YYYY-MM-DD")


def _raw_payload(value) -> tuple[str, str]:
    if isinstance(value, str):
        parsed = json.loads(value)
    else:
        parsed = value
    encoded = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SyncKey:
    instrument_id: int
    dataset: str
    source: str
    adjustment: str = "raw"

    def values(self):
        if not self.dataset or not self.source or self.adjustment not in {"raw", "qfq"}:
            raise ValueError("Invalid synchronization key")
        return self.instrument_id, self.dataset, self.source, self.adjustment


@dataclass(frozen=True)
class SyncResult:
    record_count: int
    coverage_start: str | None = None
    coverage_end: str | None = None
    data_watermark: str | None = None
    no_data: bool = False
    active_price_version_id: int | None = None
    next_full_audit_at: str | None = None
    checked_at: str | None = None  # Legacy import preserves its original source check time.

    def validate(self):
        if type(self.record_count) is not int or self.record_count < 0:
            raise ValueError("record_count must be a nonnegative integer")
        for day in (self.coverage_start, self.coverage_end, self.data_watermark):
            _day(day)
        if (self.coverage_start is None) != (self.coverage_end is None):
            raise ValueError("Both coverage bounds must be provided together")
        if self.coverage_start is not None and self.coverage_start > self.coverage_end:
            raise ValueError("Inverted coverage range")
        if self.data_watermark is not None and (self.coverage_end is None
                or not self.coverage_start <= self.data_watermark <= self.coverage_end):
            raise ValueError("Watermark must lie within coverage")
        if self.no_data and (self.record_count or self.data_watermark or self.active_price_version_id):
            raise ValueError("No-data result cannot contain records, a watermark or a price version")
        if not self.no_data and (self.coverage_start is None or self.data_watermark is None):
            raise ValueError("Successful data result requires coverage and a data watermark")
        for value in (self.next_full_audit_at, self.checked_at):
            if value is None:
                continue
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.utcoffset() != timedelta(0):
                raise ValueError("Audit timestamps must use UTC")


def sqlite_integrity(conn):
    return [row[0] for row in conn.execute("PRAGMA integrity_check")]


def foreign_key_violations(conn):
    return conn.execute("PRAGMA foreign_key_check").fetchall()


class Database:
    def __init__(self, path: Path | str = DEFAULT_DATABASE, *, journal_mode="auto", busy_timeout_ms=30000):
        self.path = Path(path).resolve()
        self.journal_mode = choose_journal_mode(journal_mode, sqlite3.sqlite_version_info)
        if type(busy_timeout_ms) is not int or busy_timeout_ms <= 0:
            raise ValueError("busy_timeout_ms must be positive")
        self.busy_timeout_ms = busy_timeout_ms

    def _open(self, mode="rw"):
        conn = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True,
                               timeout=self.busy_timeout_ms / 1000, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            conn.execute("PRAGMA synchronous=FULL")
            if mode == "ro":
                conn.execute("PRAGMA query_only=ON")
            return conn
        except BaseException:
            conn.close()
            raise

    def _validate_schema(self, conn, *, current=True):
        if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise StorageError("Not an A-stock-analysis database")
        try:
            history = conn.execute("SELECT version, name, checksum FROM schema_migrations ORDER BY version").fetchall()
        except sqlite3.DatabaseError as exc:
            raise StorageError("Missing migration history") from exc
        expected = migration_history()
        actual = [tuple(row) for row in history]
        if actual != expected[:len(actual)] or len(actual) > len(expected):
            raise StorageError("Unknown or changed database migration; use the matching application version")
        if conn.execute("PRAGMA user_version").fetchone()[0] != (actual[-1][0] if actual else 0):
            raise StorageError("Schema version and migration history disagree")
        if current and len(actual) != len(expected):
            raise StorageError("Database needs initialization/migration")
        return len(actual)

    def applied_migrations(self):
        """Check identity and migration history without creating or upgrading a file."""
        conn = self._open("ro")
        try:
            count = self._validate_schema(conn, current=False)
            if not count:
                raise StorageError("Missing database migrations")
            return count
        finally:
            conn.close()

    def validate_existing(self):
        self.applied_migrations()

    def initialize(self, *, before_migration=None):
        """Call under instance_lock before starting workers or a schema migration."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._open("rwc")
        try:
            app_id = conn.execute("PRAGMA application_id").fetchone()[0]
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if tables or app_id:
                applied = self._validate_schema(conn, current=False)
            else:
                applied = 0
            migrations = list(_migration_files())
            checkpoint('数据库打开及迁移历史核对')
            if applied and applied < len(migrations):
                backup = self.backup(self.path.parent / "backups" /
                                     f"pre-migration-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.sqlite3")
                if before_migration:
                    before_migration(backup)
            actual_mode = conn.execute(f"PRAGMA journal_mode={self.journal_mode}").fetchone()[0]
            if actual_mode != self.journal_mode:
                raise StorageError(f"Could not select journal mode {self.journal_mode}: {actual_mode}")
            if applied < 44 or any(applied < version <= len(migrations) for version in (56, 58, 70, 71)):
                conn.execute("PRAGMA foreign_keys=OFF")
                conn.execute("PRAGMA legacy_alter_table=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for version, name, checksum, sql in migrations[applied:]:
                    for statement in _sql_statements(sql):
                        conn.execute(statement)
                    if version == 68:
                        from stock_analysis.domains.xueqiu.schema_upgrade import migrate
                        migrate(conn)
                    if version == 44:
                        from stock_analysis.collection.schema_upgrade import migrate_control
                        migrate_control(conn)
                    if version == 32:
                        from stock_analysis.domains.financials.schema_upgrade import migrate_public_sources
                        migrate_public_sources(conn)
                    if version == 35:
                        migrate_financial_json(conn)
                    if version == 38:
                        from stock_analysis.domains.indices.index_price_codec import migrate
                        migrate(conn)
                    if version == 37:
                        from stock_analysis.domains.indices.schema_upgrade import migrate_single_row_prices
                        migrate_single_row_prices(conn)
                    if version == 4:
                        from stock_analysis.domains.stocks.financing_storage import migrate_financing
                        audit = migrate_financing(conn)
                        if audit["conflicts"]:
                            audit_path = self.path.parent / "backups" / f"financing-migration-audit-{uuid4().hex}.json"
                            audit_path.parent.mkdir(parents=True, exist_ok=True)
                            audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
                    conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
                                 (version, name, checksum, utc_now()))
                    conn.execute(f"PRAGMA user_version={version}")
                checkpoint('日志模式及迁移事务准备和执行')
                violation = conn.execute("PRAGMA foreign_key_check").fetchone()
                checkpoint('初始化 foreign_key_check')
                if violation:
                    raise StorageError("Migration left invalid foreign keys")
                if app_id != APPLICATION_ID:
                    conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            self._validate_schema(conn)
            runtime = {"path": str(self.path), "sqlite_version": sqlite3.sqlite_version,
                       "schema_version": migrations[-1][0], "journal_mode": actual_mode,
                       "migrated": applied < len(migrations)}
        finally:
            conn.close()
        from stock_analysis.domains.stocks.stock_search import prepare_search
        checkpoint('提交及复核数据库结构')
        prepare_search(self)
        checkpoint('个股搜索索引准备')
        return runtime

    def pending_search_keys(self, limit):
        with self.connection() as conn:
            if 'search_pinyin' not in {r['name'] for r in conn.execute('PRAGMA table_info(instruments)')}:
                return []  # Old-schema migration fixtures and tools.
            return [dict(r) for r in conn.execute(
                'SELECT id,name FROM instruments WHERE search_pinyin IS NULL OR search_initials IS NULL LIMIT ?',
                (limit,))]

    def publish_search_keys(self, rows):
        with self.connection(write=True) as conn:
            conn.executemany('UPDATE instruments SET search_pinyin=?,search_initials=? '
                'WHERE id=? AND name IS ? AND (search_pinyin IS NULL OR search_initials IS NULL)',
                ((pinyin, initials, identity, name) for identity, name, pinyin, initials in rows))

    @contextmanager
    def connection(self, *, write=False):
        """One snapshot per read; one short serialized transaction per write."""
        lock_context = _database_write_lock(self.path) if write else nullcontext()
        with lock_context:
            conn = self._open("rw" if write else "ro")
            try:
                self._validate_schema(conn)
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                if mode == "wal" and not wal_is_supported(sqlite3.sqlite_version_info):
                    raise StorageError("Unsafe WAL runtime; initialize using delete before accessing data")
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    yield conn
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
            finally:
                conn.close()

    @contextmanager
    def shared_reader(self):
        """Bind existing read repositories to one caller-owned SQLite snapshot."""
        with self.connection() as conn:
            yield SharedReader(self, conn)

    def ensure_instrument(self, code: str, name: str | None = None) -> int:
        # Keep maintenance independent of requests/plotly.
        exchange, code = stock_identity(str(code))
        while True:
            with self.connection() as conn:
                row = conn.execute('SELECT * FROM instruments WHERE exchange=? AND code=?', (exchange, code)).fetchone()
                columns = row.keys() if row else {r['name'] for r in conn.execute('PRAGMA table_info(instruments)')}
                if 'search_pinyin' not in columns:
                    break  # Preserve the pre-migration identity path for old-schema tools.
                desired = name if name is not None else row['name'] if row else None
                if (row and (name is None or row['name'] == name)
                        and row['search_pinyin'] is not None and row['search_initials'] is not None):
                    return row['id']
            from stock_analysis.domains.stocks.stock_search import generate_keys
            pinyin, initials = generate_keys([desired or ''])[0]
            with self.connection(write=True) as conn:
                current = conn.execute('SELECT name FROM instruments WHERE exchange=? AND code=?', (exchange, code)).fetchone()
                if name is None and current and current['name'] != desired:
                    continue  # Retry against the name that actually won the concurrent write.
                conn.execute('INSERT INTO instruments(exchange,code,name,created_at,search_pinyin,search_initials) '
                    'VALUES (?,?,?,?,?,?) ON CONFLICT(exchange,code) DO UPDATE SET '
                    'name=coalesce(excluded.name,instruments.name),search_pinyin=excluded.search_pinyin,'
                    'search_initials=excluded.search_initials', (exchange, code, desired, utc_now(), pinyin, initials))
                return conn.execute('SELECT id FROM instruments WHERE exchange=? AND code=?', (exchange, code)).fetchone()[0]
        with self.connection(write=True) as conn:
            conn.execute("INSERT INTO instruments(exchange, code, name, created_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(exchange, code) DO UPDATE SET name=coalesce(excluded.name, instruments.name)",
                         (exchange, code, name, utc_now()))
            return conn.execute("SELECT id FROM instruments WHERE exchange=? AND code=?",
                                (exchange, code)).fetchone()[0]

    def upsert_financial_reports(self, conn, key: SyncKey, run_id: int, rows: list[dict]) -> dict:
        if not key.dataset.startswith("financial:") or key.adjustment != "raw":
            raise ValueError("Expected a financial report synchronization key")
        report_type = key.dataset.removeprefix("financial:")
        from stock_analysis.collection.publication_counts import counts, observe, published
        counters = counts(len(rows))
        old = {r['period']: (r['content_hash'],r['publish_date'],r['update_time']) for r in conn.execute(
            'SELECT period,content_hash,publish_date,update_time FROM financial_reports WHERE instrument_id=? AND source=? AND report_type=?',
            (key.instrument_id,key.source,report_type))}
        for row in rows:
            _day(row["period"])
            _day(row.get("publish_date"))
            raw_json, content_hash = _raw_payload(row["raw_json"])
            observe(counters, old.get(row['period']), (content_hash,row.get('publish_date'),row.get('update_time')))
            conn.execute(
                "INSERT INTO financial_reports(instrument_id,source,report_type,period,publish_date,update_time,"
                "raw_json,content_hash,obtained_at,run_id) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(instrument_id,source,report_type,period) DO UPDATE SET "
                "publish_date=excluded.publish_date,update_time=excluded.update_time,raw_json=excluded.raw_json,"
                "content_hash=excluded.content_hash,obtained_at=excluded.obtained_at,run_id=excluded.run_id",
                (key.instrument_id, key.source, report_type, row["period"], row.get("publish_date"),
                 row.get("update_time"), compress_json(raw_json), content_hash, utc_now(), run_id))
        return published(counters)

    def financial_reports(self, instrument_id: int, source: str, report_type: str) -> list[dict]:
        with self.connection() as conn:
            return [financial_row(row) for row in conn.execute(
                "SELECT * FROM financial_reports WHERE instrument_id=? AND source=? AND report_type=? ORDER BY period",
                (instrument_id, source, report_type))]

    def upsert_dividend_events(self, conn, key: SyncKey, run_id: int, rows: list[dict]) -> dict:
        if key.dataset != "dividends" or key.adjustment != "raw":
            raise ValueError("Expected a dividend synchronization key")
        from stock_analysis.collection.publication_counts import counts, observe, published
        counters = counts(len(rows))
        fields = ('source_event_id','report_period','proposal_date','notice_date','registration_date','ex_dividend_date','status','cash_per_ten','content_hash')
        old = {r['event_key']:tuple(r[f] for f in fields) for r in conn.execute(
            'SELECT event_key,'+','.join(fields)+' FROM dividend_events WHERE instrument_id=? AND source=?',(key.instrument_id,key.source))}
        for row in rows:
            for field in ("report_period", "proposal_date", "notice_date", "registration_date",
                          "ex_dividend_date"):
                _day(row.get(field))
            raw_json, content_hash = _raw_payload(row["raw_json"])
            observe(counters, old.get(row['event_key']), tuple(content_hash if f=='content_hash' else row.get(f) for f in fields))
            conn.execute(
                "INSERT INTO dividend_events(instrument_id,source,event_key,source_event_id,report_period,"
                "proposal_date,notice_date,registration_date,ex_dividend_date,status,cash_per_ten,raw_json,"
                "content_hash,obtained_at,run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(instrument_id,source,event_key) DO UPDATE SET "
                "source_event_id=excluded.source_event_id,report_period=excluded.report_period,"
                "proposal_date=excluded.proposal_date,notice_date=excluded.notice_date,"
                "registration_date=excluded.registration_date,ex_dividend_date=excluded.ex_dividend_date,"
                "status=excluded.status,cash_per_ten=excluded.cash_per_ten,raw_json=excluded.raw_json,"
                "content_hash=excluded.content_hash,obtained_at=excluded.obtained_at,run_id=excluded.run_id",
                (key.instrument_id, key.source, row["event_key"], row.get("source_event_id"),
                 row.get("report_period"), row.get("proposal_date"), row.get("notice_date"),
                 row.get("registration_date"), row.get("ex_dividend_date"), row["status"],
                 row.get("cash_per_ten"), raw_json, content_hash, utc_now(), run_id))
        return published(counters)

    def dividend_events(self, instrument_id: int, source: str) -> list[dict]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM dividend_events WHERE instrument_id=? AND source=? "
                "ORDER BY coalesce(ex_dividend_date,notice_date,proposal_date),id",
                (instrument_id, source))]

    def upsert_valuation_observations(self, conn, key: SyncKey, run_id: int, rows: list[dict]) -> dict:
        if not key.dataset.startswith("valuation:") or key.adjustment != "raw":
            raise ValueError("Expected a valuation synchronization key")
        metric = key.dataset.removeprefix("valuation:")
        from stock_analysis.collection.publication_counts import counts, observe, published
        counters = counts(len(rows))
        old = {r['observed_on']:(r['value'],r['sampling_version']) for r in conn.execute(
            'SELECT observed_on,value,sampling_version FROM valuation_observations WHERE instrument_id=? AND source=? AND metric=?',
            (key.instrument_id,key.source,metric))}
        for row in rows:
            _day(row["observed_on"])
            raw_json, content_hash = _raw_payload(row["raw_json"])
            observe(counters, old.get(row['observed_on']), (row['value'],row['sampling_version']))
            window_value = row.get("source_windows_json", row.get("source_windows", []))
            windows = json.dumps(json.loads(window_value) if isinstance(window_value, str) else window_value,
                                 ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                "INSERT INTO valuation_observations(instrument_id,source,metric,observed_on,value,source_windows_json,"
                "sampling_version,raw_json,content_hash,obtained_at,run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(instrument_id,source,metric,observed_on) DO UPDATE SET "
                "value=excluded.value,source_windows_json=excluded.source_windows_json,"
                "sampling_version=excluded.sampling_version,raw_json=excluded.raw_json,"
                "content_hash=excluded.content_hash,obtained_at=excluded.obtained_at,run_id=excluded.run_id",
                (key.instrument_id, key.source, metric, row["observed_on"], row["value"], windows,
                 row["sampling_version"], raw_json, content_hash, utc_now(), run_id))
        return published(counters)

    def valuation_observations(self, instrument_id: int, source: str, metric: str) -> list[dict]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM valuation_observations WHERE instrument_id=? AND source=? AND metric=? ORDER BY observed_on",
                (instrument_id, source, metric))]

    def insert_industry_snapshot(self, conn, key: SyncKey, run_id: int, row: dict) -> None:
        if key.dataset != "industry" or key.adjustment != "raw":
            raise ValueError("Expected an industry synchronization key")
        raw_json, content_hash = _raw_payload(row["raw_json"])
        conn.execute(
            "INSERT INTO industry_snapshots(instrument_id,source,snapshot_at,industry_name,industry_code,"
            "classification_basis,raw_json,content_hash,run_id) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(instrument_id,source,snapshot_at) DO UPDATE SET "
            "industry_name=excluded.industry_name,industry_code=excluded.industry_code,"
            "classification_basis=excluded.classification_basis,raw_json=excluded.raw_json,"
            "content_hash=excluded.content_hash,run_id=excluded.run_id",
            (key.instrument_id, key.source, row["snapshot_at"], row["industry_name"],
             row.get("industry_code"), row["classification_basis"], raw_json, content_hash, run_id))

    def record_legacy_import(self, conn, key: SyncKey, run_id: int, path: str, content_hash: str,
                             record_count: int) -> bool:
        existing = conn.execute("SELECT content_hash FROM legacy_imports WHERE path=? AND dataset=?",
                                (str(path), key.dataset)).fetchone()
        if existing:
            if existing[0] != content_hash:
                raise StorageError("Legacy import path/dataset already records different contents")
            return False
        conn.execute("INSERT INTO legacy_imports VALUES (?,?,?,?,?,?,?)",
                     (str(path), content_hash, key.dataset, key.instrument_id, run_id, record_count, utc_now()))
        return True

    def insert_legacy_valuation_snapshot(self, conn, key: SyncKey, run_id: int, source_path: str,
                                         observed_month: str, methodology_version: str, row) -> None:
        if key.dataset != "valuation_legacy" or key.adjustment != "raw":
            raise ValueError("Expected a legacy valuation synchronization key")
        if len(observed_month) != 7:
            raise ValueError("Observed month must be YYYY-MM")
        _day(observed_month + "-01")
        raw_json, _ = _raw_payload(row)
        conn.execute(
            "INSERT INTO legacy_valuation_snapshots(instrument_id,source_path,observed_month,"
            "methodology_version,row_json,imported_at,run_id) VALUES (?,?,?,?,?,?,?)",
            (key.instrument_id, str(source_path), observed_month, methodology_version,
             raw_json, utc_now(), run_id))

    def start_sync(self, key: SyncKey, *, parser_version: str, methodology_version: str,
                   trigger_reason="refresh", requested_start=None, requested_end=None) -> int:
        from stock_analysis.collection.execution_context import current_execution

        context = current_execution.get() or {}
        operation = context.get('operation_id')
        operation = operation if isinstance(operation, str) and operation.startswith('stock:') else None
        _day(requested_start)
        _day(requested_end)
        if not parser_version or not methodology_version:
            raise ValueError("Parser and methodology versions are required")
        with self.connection(write=True) as conn:
            conn.execute("INSERT INTO sync_state(instrument_id, dataset, source, adjustment, data_status) "
                         "VALUES (?, ?, ?, ?, 'uninitialized') ON CONFLICT DO NOTHING", key.values())
            revision = conn.execute("SELECT revision FROM sync_state WHERE "
                                    "instrument_id=? AND dataset=? AND source=? AND adjustment=?", key.values()).fetchone()[0]
            run = conn.execute(
                "INSERT INTO sync_runs(instrument_id, dataset, source, adjustment, parser_version, "
                "methodology_version, trigger_reason, requested_start, requested_end, started_at, status, base_revision) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)",
                (*key.values(), parser_version, methodology_version, trigger_reason,
                 requested_start, requested_end, utc_now(), revision)).lastrowid
            if operation is not None:
                conn.execute('UPDATE sync_runs SET operation_id=? WHERE id=?', (operation, run))
            return run

    def fail_sync(self, run_id: int, error: str, *, superseded=False, collection_batch_id: int | None = None):
        with self.connection(write=True) as conn:
            changed = conn.execute("UPDATE sync_runs SET status=?, finished_at=?, error=? "
                                   "WHERE id=? AND status='running'",
                                   ("superseded" if superseded else "failed", utc_now(), str(error)[:2000], run_id)).rowcount
            if changed != 1:
                raise StorageError("Synchronization run is missing or already finished")
            if collection_batch_id is not None:
                from stock_analysis.collection.execution_context import current_execution
                context = current_execution.get() or {}
                callback = context.get('batch_complete')
                if callback and callback(conn, collection_batch_id, run_id, 'cancelled' if type(error).__name__=='Cancelled' else 'failed', error=str(error)):
                    return
                batch_status = "cancelled" if type(error).__name__ == "Cancelled" else "failed"
                conn.execute("UPDATE collection_batches SET status=?,finished_at=?,error=? "
                             "WHERE id=? AND status='running'",
                             (batch_status, utc_now(), type(error).__name__ if isinstance(error, BaseException) else "failed",
                              collection_batch_id))
                if conn.execute("SELECT changes()").fetchone()[0] != 1:
                    raise StorageError("Public collection batch is missing or already finished")

    def complete_sync(self, run_id: int, result: SyncResult, write_records: Callable[[sqlite3.Connection], dict | None], *,
                      collection_batch_id: int | None = None, batch_result: dict | None = None):
        """Atomically commit caller's validated facts, successful run and state.

        write_records must only issue local SQL on this connection. Do not perform
        source requests here. Domain validation/UPSERT policies belong to P2/P3.
        A returned counter dict is published with the public batch in this same
        transaction; failed or rolled-back facts cannot publish success counts.
        """
        try:
            result.validate()
            with self.connection(write=True) as conn:
                run = conn.execute("SELECT * FROM sync_runs WHERE id=? AND status='running'", (run_id,)).fetchone()
                if run is None:
                    raise StorageError("Synchronization run is missing or already finished")
                key = tuple(run[f] for f in ("instrument_id", "dataset", "source", "adjustment"))
                state = conn.execute("SELECT * FROM sync_state WHERE "
                                     "instrument_id=? AND dataset=? AND source=? AND adjustment=?", key).fetchone()
                if state["revision"] != run["base_revision"]:
                    raise StaleSyncError("A newer synchronization has already committed")
                if result.no_data and state["data_status"] == "data":
                    raise StorageError("No-data response cannot replace previously known data")
                if state["data_status"] == "data" and (
                        result.coverage_start > state["coverage_start"]
                        or result.coverage_end < state["coverage_end"]
                        or result.data_watermark < state["data_watermark"]):
                    raise StorageError("Successful coverage/watermark cannot move backward")
                publication = write_records(conn)
                now = utc_now()
                conn.execute("UPDATE sync_runs SET status=?, finished_at=?, record_count=? WHERE id=?",
                             ("no_data" if result.no_data else "success", now, result.record_count, run_id))
                conn.execute(
                    "UPDATE sync_state SET revision=revision+1, data_status=?, coverage_start=?, coverage_end=?, "
                    "data_watermark=?, checked_at=?, succeeded_at=?, next_full_audit_at=?, "
                    "last_success_run_id=?, active_price_version_id=? WHERE "
                    "instrument_id=? AND dataset=? AND source=? AND adjustment=?",
                    ("no_data" if result.no_data else "data", result.coverage_start, result.coverage_end,
                     result.data_watermark, result.checked_at or now, now, result.next_full_audit_at, run_id,
                     result.active_price_version_id if result.active_price_version_id is not None
                     else state["active_price_version_id"], *key))
                if collection_batch_id is not None:
                    from stock_analysis.collection.execution_context import current_execution
                    context = current_execution.get() or {}
                    callback = context.get('batch_complete')
                    counts = {**(batch_result or {}), **(publication if isinstance(publication,dict) else {})}
                    if callback and callback(conn, collection_batch_id, run_id, 'complete', counts):
                        return
                    conn.execute("UPDATE collection_batches SET status='complete',coverage_status='unknown',finished_at=?,"
                                 "result_json=?,error=NULL WHERE id=? AND status='running'",
                                 (now, json.dumps({**(batch_result or {}), **(publication if isinstance(publication,dict) else {})}, ensure_ascii=False, sort_keys=True,
                                                  separators=(",", ":"), allow_nan=False), collection_batch_id))
                    if conn.execute("SELECT changes()").fetchone()[0] != 1:
                        raise StorageError("Public collection batch is missing or already finished")
        except Exception as exc:
            # The facts/state transaction has rolled back before recording failure.
            with self.connection() as conn:
                running = conn.execute("SELECT status FROM sync_runs WHERE id=?", (run_id,)).fetchone()
            if running is not None and running["status"] == "running":
                self.fail_sync(run_id, exc, superseded=isinstance(exc, StaleSyncError),
                               collection_batch_id=collection_batch_id)
            raise

    def recover_interrupted_runs(self) -> int:
        """Only on startup under the exclusive instance lock, before any workers."""
        with self.connection(write=True) as conn:
            recovered = conn.execute("UPDATE sync_runs SET status='failed', finished_at=?, "
                                     "error='Application exited before synchronization completed' "
                                     "WHERE status='running'", (utc_now(),)).rowcount
            conn.execute("UPDATE collection_batches SET status='failed',finished_at=?,error=coalesce(error,"
                         "(SELECT error FROM sync_runs WHERE id=collection_batches.sync_run_id),'Interrupted stock sync') "
                         "WHERE domain='stock' AND status='running' AND sync_run_id IN "
                         "(SELECT id FROM sync_runs WHERE status IN ('failed','success','no_data'))",
                         (utc_now(),))
            conn.execute("DELETE FROM adjusted_price_versions WHERE status='candidate' AND run_id IN "
                         "(SELECT id FROM sync_runs WHERE status IN ('failed','superseded'))")
            return recovered

    def _check_relationships(self, conn, schema_count):
        invalid_runs = conn.execute(
            "SELECT count(*) FROM sync_state s LEFT JOIN sync_runs r ON r.id=s.last_success_run_id "
            "WHERE (s.data_status<>'uninitialized' AND s.last_success_run_id IS NULL) OR "
            "(s.data_status='uninitialized' AND s.last_success_run_id IS NOT NULL) OR "
            "r.status NOT IN ('success','no_data') OR "
            "(s.data_status='data' AND r.status<>'success') OR "
            "(s.data_status='no_data' AND r.status<>'no_data')").fetchone()[0]
        checkpoint('同步状态关联检查')
        invalid_versions = conn.execute(
            "SELECT count(*) FROM adjusted_price_versions v WHERE v.status='complete' AND "
            "(v.row_count <> (SELECT count(*) FROM adjusted_daily_prices p WHERE p.version_id=v.id) "
            "OR v.coverage_start <> (SELECT min(trade_date) FROM adjusted_daily_prices p WHERE p.version_id=v.id) "
            "OR v.coverage_end <> (SELECT max(trade_date) FROM adjusted_daily_prices p WHERE p.version_id=v.id))").fetchone()[0]
        invalid_active = conn.execute(
            "SELECT count(*) FROM sync_state s JOIN adjusted_price_versions v ON v.id=s.active_price_version_id "
            "JOIN sync_runs r ON r.id=v.run_id "
            "WHERE v.status<>'complete' OR s.coverage_start IS NULL OR s.coverage_end IS NULL "
            "OR v.coverage_start<>s.coverage_start OR v.coverage_end<>s.coverage_end "
            "OR r.status<>'success'").fetchone()[0]
        checkpoint('复权价格版本及覆盖检查')
        invalid_provenance = 0
        for table, dataset in (("financing_daily", "financing"),
                               ("shareholder_observations", "shareholders"),
                               ("raw_daily_prices", "prices_raw"),
                               ("adjusted_price_versions", "prices_adjusted")):
            invalid_provenance += conn.execute(
                f"SELECT count(*) FROM {table} f JOIN sync_runs r ON r.id=f.run_id "
                "WHERE f.instrument_id<>r.instrument_id OR f.source<>r.source OR r.dataset<>? "
                + ("OR r.status<>'success' OR r.adjustment<>'raw'" if table != "adjusted_price_versions"
                   else "OR r.adjustment<>f.adjustment"),
                (dataset,)).fetchone()[0]
            checkpoint(f'来源检查 {table}')
        if schema_count >= 3:
            p4_rules = (
                ("financial_reports", "r.dataset<>'financial:'||f.report_type OR r.source<>f.source"),
                ("dividend_events", "r.dataset<>'dividends' OR r.source<>f.source"),
                ("valuation_observations", "r.dataset<>'valuation:'||f.metric OR r.source<>f.source"),
                ("industry_snapshots", "r.dataset<>'industry' OR r.source<>f.source"),
                ("legacy_valuation_snapshots", "r.dataset<>'valuation_legacy'"),
                ("legacy_imports", "r.dataset<>f.dataset"),
            )
            for table, rule in p4_rules:
                invalid_provenance += conn.execute(
                    f"SELECT count(*) FROM {table} f JOIN sync_runs r ON r.id=f.run_id "
                    f"WHERE f.instrument_id<>r.instrument_id OR {rule} OR "
                    + ("r.status NOT IN ('success','no_data')" if table == "legacy_imports"
                       else "r.status<>'success'")
                ).fetchone()[0]
                checkpoint(f'来源检查 {table}')
            invalid_provenance += conn.execute(
                "SELECT count(*) FROM report_overrides f LEFT JOIN sync_runs r ON r.id=f.run_id "
                "WHERE (f.origin='manual' AND f.run_id IS NOT NULL) "
                "OR (f.origin='legacy' AND (r.id IS NULL OR r.instrument_id<>f.instrument_id "
                "OR r.dataset<>'report_overrides' OR r.status<>'success'))"
            ).fetchone()[0]
            checkpoint('财报修订来源检查')
        if schema_count >= 34:
            invalid_provenance += conn.execute(
                "SELECT count(*) FROM business_segment_versions v JOIN sync_runs r ON r.id=v.run_id "
                "JOIN collection_batches b ON b.id=v.batch_id WHERE r.instrument_id<>v.instrument_id "
                "OR r.dataset<>'business_segments' OR r.source<>v.source OR r.status<>'success' " +
                ("OR NOT ((b.status='complete' AND b.sync_run_id IS r.id) OR EXISTS(SELECT 1 FROM json_each(b.scope_json,'$.stock_members') m WHERE json_extract(m.value,'$.sync_run_id')=r.id AND json_extract(b.result_json,'$.stock_results.'||json_extract(m.value,'$.code')||'.status')='complete')) " if schema_count >= 45 else
                 "OR b.status<>'complete' OR b.sync_run_id IS NOT r.id " if schema_count >= 44 else "OR b.status<>'complete' OR b.operation_id<>'sync_runs:'||r.id ") +
                "OR v.row_count<>(SELECT count(*) FROM business_segment_items i WHERE i.version_id=v.id)"
            ).fetchone()[0]
            invalid_provenance += conn.execute(
                "SELECT count(*) FROM business_segment_items i JOIN business_segment_versions v ON v.id=i.version_id "
                "JOIN collection_sources s ON s.id=i.source_id WHERE i.batch_id<>v.batch_id OR s.batch_id<>i.batch_id "
                "OR s.source_system<>CASE v.source WHEN 'stockanalysis:hk-segment-revenue' "
                "THEN 'stockanalysis' ELSE 'eastmoney' END OR s.dataset<>'stock.business_segments'"
            ).fetchone()[0]
            checkpoint('业务分部版本及来源检查')
        if invalid_runs or invalid_versions or invalid_active or invalid_provenance:
            raise StorageError("Successful synchronization/price version relationships are inconsistent")

    def check_startup(self, *, integrity):
        """Check the initialized main database. Its initialization verified foreign keys."""
        with self.connection() as conn:
            checkpoint('只读启动检查及迁移历史核对')
            if integrity:
                issues = sqlite_integrity(conn)
                checkpoint('SQLite integrity_check')
                if issues != ["ok"]:
                    raise StorageError(f"Database integrity failed: {issues}")
            self._check_relationships(conn, len(migration_history()))

    def check(self, *, current=True):
        """Check SQLite structure, foreign keys and business relationships."""
        conn = self._open("ro")
        try:
            conn.execute("BEGIN")
            schema_count = self._validate_schema(conn, current=current)
            checkpoint('只读检查连接及迁移历史核对')
            integrity = sqlite_integrity(conn)
            checkpoint('SQLite integrity_check')
            foreign_keys = foreign_key_violations(conn)
            checkpoint('完整性校验 foreign_key_check')
            if integrity != ["ok"] or foreign_keys:
                raise StorageError(f"Database integrity failed: {integrity}; foreign keys: {len(foreign_keys)}")
            self._check_relationships(conn, schema_count)
            result = {"path": str(self.path), "sqlite_version": sqlite3.sqlite_version,
                    "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
                    "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
                    "integrity": "ok", "instruments": conn.execute("SELECT count(*) FROM instruments").fetchone()[0]}
            if schema_count >= 3:
                result["p4_facts"] = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                                      for table in ("financial_reports", "dividend_events", "valuation_observations",
                                                    "industry_snapshots", "report_overrides", "legacy_valuation_snapshots")}
            return result
        finally:
            conn.close()

    def backup(self, destination: Path | str) -> Path:
        """Online Backup API, validate a self-contained DELETE-mode copy before publish."""
        destination = Path(destination).resolve()
        if destination == self.path or destination.exists():
            raise StorageError("Backup destination must be a new file")
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".sqlite-backup-", suffix=".tmp", dir=destination.parent)
        os.close(fd)
        temporary = Path(temp_name)
        source = target = None
        try:
            source = self._open("ro")
            self._validate_schema(source, current=False)
            target = sqlite3.connect(temporary)
            source.backup(target, pages=256, sleep=0.05)
            target.execute("PRAGMA journal_mode=DELETE")
            target.close()
            target = None
            checkpoint('SQLite 备份复制完成，开始副本校验')
            Database(temporary, journal_mode="delete").check(current=False)
            checkpoint('备份副本校验结束')
            # Avoid overwriting a backup created concurrently by another process.
            if os.name == "nt":
                # Windows rename fails if the destination exists, unlike POSIX.
                # It also works on volumes/providers which prohibit hard links.
                os.rename(temporary, destination)
            else:
                os.link(temporary, destination)
            return destination
        finally:
            if target is not None:
                target.close()
            if source is not None:
                source.close()
            temporary.unlink(missing_ok=True)

    def _automatic_snapshots(self) -> list[tuple[date, Path]]:
        archive = self.path.parent / "backups"
        cloud = archive / "stock_cloud_bkp"
        prefix = f"{self.path.stem}-daily-"
        snapshots = []
        for folder in (cloud, archive):
            for candidate in folder.glob(f"{prefix}*.sqlite3"):
                token = candidate.stem[len(prefix):].split("-cloud-", 1)[0]
                try:
                    snapshot_day = date.fromisoformat(token)
                except ValueError:
                    continue
                if token == snapshot_day.isoformat() and candidate.is_file():
                    snapshots.append((snapshot_day, candidate))
        return sorted(snapshots, key=lambda item: (
            item[0], item[1].parent == cloud, item[1].stat().st_mtime), reverse=True)

    def automatic_backup(self) -> None:
        """Apply regular snapshot retention and the seven-day UTC interval."""
        from stock_analysis.collection.execution_context import current_execution
        from stock_analysis.infrastructure.process_coordination import process_lock

        cancel = (current_execution.get() or {}).get('cancelled')
        def check_cancelled():
            if cancel and cancel():
                from stock_analysis.collection.collection import Cancelled
                raise Cancelled('等待自动备份时收到取消请求')

        with process_lock(self.path, 'automatic-backup', check_cancelled=check_cancelled if cancel else None):
            self._automatic_backup()

    def _automatic_backup(self) -> None:
        today = datetime.now(timezone.utc).date()
        earliest_recent = today - timedelta(days=6)
        snapshots = self._automatic_snapshots()
        if any(earliest_recent <= snapshot_day <= today for snapshot_day, _ in snapshots):
            for _, candidate in snapshots[AUTOMATIC_BACKUP_KEEP:]:
                candidate.unlink()
            return
        self.daily_backup(day=today, keep=AUTOMATIC_BACKUP_KEEP)

    def daily_backup(self, directory: Path | str | None = None, *, keep=7, day: date | None = None, verify_existing=True) -> Path:
        if type(keep) is not int or keep < 1:
            raise ValueError("keep must be positive")
        day = day or datetime.now(timezone.utc).date()
        # The default daily snapshot is the single cloud-sync copy. Historical
        # daily snapshots are archived in backups/ beside migration snapshots.
        cloud_directory = directory is None
        directory = (self.path.parent / "backups" / "stock_cloud_bkp" if cloud_directory
                     else Path(directory).resolve())
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.path.stem}-daily-{day.isoformat()}.sqlite3"
        if path.exists() and not verify_existing:
            pass
        elif not path.exists():
            self.backup(path)
        else:
            Database(path, journal_mode="delete").check(current=False)
        if cloud_directory:
            archive_directory = self.path.parent / "backups"
            for candidate in directory.glob(f"{self.path.stem}-daily-*.sqlite3"):
                token = candidate.name[len(self.path.stem) + len("-daily-"):-len(".sqlite3")]
                try:
                    _day(token)
                except ValueError:
                    continue
                if candidate == path:
                    continue
                archived = archive_directory / candidate.name
                if archived.exists():
                    # Preserve both snapshots if a legacy backup already uses
                    # this date; do not replace or hash a potentially huge file.
                    archived = archive_directory / f"{candidate.stem}-cloud-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}{candidate.suffix}"
                os.replace(candidate, archived)
            for _, candidate in self._automatic_snapshots()[keep:]:
                candidate.unlink()
            return path
        # Only the exact daily names owned by this database; pre-migration files stay.
        owned = []
        for candidate in directory.glob(f"{self.path.stem}-daily-*.sqlite3"):
            token = candidate.name[len(self.path.stem) + len("-daily-"):-len(".sqlite3")]
            try:
                _day(token)
            except ValueError:
                continue
            owned.append(candidate)
        for candidate in sorted(owned, reverse=True)[keep:]:
            candidate.unlink()
        return path


class SharedReader(Database):
    """Read methods inherit SQL mappings; nested contexts never open connections."""

    def __init__(self, database, conn):
        self.path = database.path
        self.conn = conn

    @contextmanager
    def connection(self, *, write=False):
        if write:
            raise StorageError("Shared snapshot is read-only")
        yield self.conn


@contextmanager
def instance_lock(database_path: Path | str):
    """OS lock is released on crash; the persistent lock file is not a stale lock."""
    path = Path(str(Path(database_path).resolve()) + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    locked = False
    try:
        if path.stat().st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise StorageError("Another application/maintenance instance is using this database") from exc
        yield
    finally:
        if locked:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def restore_backup(source: Path | str, destination: Path | str) -> Path:
    """Restore to a new file only; never overwrite a running or valuable database."""
    destination = Path(destination).resolve()
    with instance_lock(destination):
        if destination.exists() or any(Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise StorageError("Restore destination or its sidecars already exist; restore to a new path")
        return Database(source, journal_mode="delete").backup(destination)


def main():
    parser = argparse.ArgumentParser(description="SQLite initialization, verification and consistent backup")
    parser.add_argument("command", choices=("init", "check", "backup", "restore"))
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--journal-mode", choices=("auto", "delete", "wal"), default="auto")
    parser.add_argument("--output", type=Path, help="New file for backup/restore")
    args = parser.parse_args()
    db = Database(args.database, journal_mode=args.journal_mode)
    if args.command == "init":
        with instance_lock(db.path):
            result = db.initialize()
    elif args.command == "check":
        result = db.check()
    else:
        if args.output is None:
            parser.error("backup/restore require --output (a new file)")
        result = {"path": str(db.backup(args.output) if args.command == "backup"
                              else restore_backup(db.path, args.output))}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
