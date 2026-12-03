import sqlite3
import subprocess
import sys
from datetime import date, timedelta

import pytest

from stock_analysis.collection.collection import archive_source, begin_batch, parsed_source
from stock_analysis.domains.market.trading_calendar import prepare_calendar, publish_calendar
from stock_analysis.infrastructure.storage import Database


def dates(count=1100):
    return {(date(2024, 1, 1) + timedelta(days=index)).isoformat() for index in range(count)}


def archive(db, timestamp):
    batch = begin_batch(db, 'test', 'index.calendar', 'sina')
    source = archive_source(db, batch, 'sina', 'index.calendar', {}, 1, raw=b'calendar', obtained_at=timestamp)
    parsed_source(db, source)
    return source


def test_latest_calendar_updates_only_changed_dates_and_rejects_late_or_short_input(tmp_path):
    db = Database(tmp_path / 'calendar.sqlite3')
    db.initialize()
    first = archive(db, '2026-10-11T00:00:00+00:00')
    later = archive(db, '2026-12-03T00:00:00+00:00')
    changed = archive(db, '2026-12-05T00:00:00+00:00')
    older = archive(db, '2026-12-04T00:00:00+00:00')
    short = archive(db, '2026-12-06T00:00:00+00:00')
    initial = dates()
    assert publish_calendar(db, initial, first) == (initial, first)
    assert publish_calendar(db, initial, later) == (initial, first)
    with db.connection() as conn:
        assert conn.execute('SELECT source_id,checked_source_id FROM market_trading_calendar_state').fetchone()[:] == (first, later)
    revised = dates(1101) - {'2024-01-05'}
    assert publish_calendar(db, revised, changed) == (revised, changed)
    assert publish_calendar(db, initial, older) == (revised, changed)
    with pytest.raises(ValueError, match='回缩'):
        publish_calendar(db, initial, short)
    assert prepare_calendar(db) == (revised, changed)
    with db.connection() as conn:
        assert conn.execute('SELECT count(*) FROM market_trading_calendar').fetchone()[0] == len(revised)
        assert conn.execute('SELECT count(*) FROM market_trading_calendar_state').fetchone()[0] == 1


def test_calendar_restored_from_sqlite_only_uses_no_archive_or_heavy_imports(tmp_path):
    db = Database(tmp_path / 'calendar.sqlite3')
    db.initialize()
    source = archive(db, '2026-10-11T00:00:00+00:00')
    assert prepare_calendar(db, decode=lambda raw: dates() if raw == 'calendar' else set()) == (dates(), source)
    restored = tmp_path / 'new' / 'restored.sqlite3'
    restored.parent.mkdir()
    with db.connection() as original, sqlite3.connect(restored) as copy:
        original.backup(copy)
    probe = '''
import sys
from stock_analysis.domains.market import trading_calendar as calendar
from stock_analysis.infrastructure.storage import Database
def fail(*args, **kwargs):
    raise AssertionError('normal calendar reads must not open archive or decode')
calendar.read_source = fail
modules = {'akshare', 'pandas', 'py_mini_racer', 'stock_analysis.domains.market.sina_trading_calendar_parser'}
assert modules.isdisjoint(sys.modules)
days, source = calendar.prepare_calendar(Database(sys.argv[1]), decode=fail)
assert len(days) == 1100 and source == int(sys.argv[2])
assert modules.isdisjoint(sys.modules)
'''
    subprocess.run([sys.executable, '-B', '-c', probe, str(restored), str(source)], check=True)
