import gzip
from io import BytesIO
import json
from unittest.mock import Mock

import pytest

from stock_analysis import application as app
from stock_analysis.domains.stocks import dashboard
from stock_analysis.domains.stocks.dashboard_cache import DashboardCache
from stock_analysis.domains.stocks.data_service import StockDataService
from stock_analysis.http.server import Handler
from stock_analysis.infrastructure.storage import Database, SyncKey, SyncResult


def test_per_stock_idle_and_lru():
    now = [0]
    cache = DashboardCache(clock=lambda: now[0])
    for i in range(10):
        cache.render(i, 'trend', 'a', lambda: i)
    now[0] = 100
    assert cache.render(0, 'trend', 'a', lambda: pytest.fail('miss')) == b'0'
    cache.render(10, 'panels', 'b', lambda: 1)
    assert len(cache.entries) == 10 and 1 not in cache.entries
    now[0] = 3600
    assert cache.expire_idle() == 8
    assert list(cache.entries) == [0, 10]
    now[0] += 100
    assert cache.expire_idle() == 2 and cache.size == 0


def test_serialized_byte_budget_counts_both_parts_and_replacements():
    cache = DashboardCache(budget=8)
    cache.render(1, 'trend', 'a', lambda: '股')
    cache.render(1, 'panels', 'b', lambda: 123)
    assert cache.size == 8
    cache.render(1, 'panels', 'c', lambda: 1)
    assert cache.size == 6
    cache.render(2, 'trend', 'd', lambda: 123)
    assert list(cache.entries) == [2] and cache.size == 3
    cache.render(3, 'trend', 'e', lambda: 'too big')
    assert cache.size == 3
    cache.clear()
    assert not cache.entries and not cache.size


def test_split_snapshot_invalidation_and_initial_visit(monkeypatch):
    db = Database(app.settings.DATABASE_PATH)
    db.initialize()
    service = StockDataService(app.settings, initialized_db=db)
    code = '601919'
    initial = dashboard.read(service, code, defer=True)
    assert initial['collection']['needs_initial'] and 'dashboard_snapshot' not in initial
    identity = db.ensure_instrument(code)
    run = db.start_sync(SyncKey(identity, 'financial:lrb', 'test'), parser_version='test', methodology_version='test')
    db.complete_sync(run, SyncResult(0, no_data=True), lambda conn: None)
    valuation = Mock(wraps=dashboard._p4_valuation_payload)
    monkeypatch.setattr(dashboard, '_p4_valuation_payload', valuation)
    trend = dashboard.read(service, code, defer=True)
    assert 'valuation' not in trend and not valuation.called
    stamp = trend.pop('dashboard_snapshot')
    with pytest.raises(ValueError, match='首屏与补充面板'):
        dashboard.read(service, code, defer=True, expected=stamp)
    panels = dashboard.read(service, code, expected=stamp)
    assert {**trend, **json.loads(panels)} == dashboard.read(service, code)
    assert valuation.call_count == 1
    monkeypatch.setattr(StockDataService, 'shared_projection', lambda *_: (7, [], []))
    with pytest.raises(dashboard.SnapshotChanged):
        dashboard.read(service, code, expected=stamp)
    assert dashboard.read(service, code, defer=True)['dashboard_snapshot'] != stamp


@pytest.mark.parametrize('accept,compressed', [('br, gzip', True), ('gzip;q=0', False), ('', False)])
def test_panel_compression(accept, compressed):
    handler = Mock(headers={'Accept-Encoding': accept}, wfile=BytesIO())
    body = b'hello' * 5000
    Handler._send_body(handler, 200, body, 'application/json', compress=True)
    raw = handler.wfile.getvalue()
    assert (gzip.decompress(raw) if compressed else raw) == body
    handler.send_header.assert_any_call('Vary', 'Accept-Encoding')
    handler.send_header.assert_any_call('Content-Length', str(len(raw)))
