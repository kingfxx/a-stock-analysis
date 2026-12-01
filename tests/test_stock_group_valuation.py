import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from stock_analysis import application as app
from stock_analysis.domains.stocks.stock_library import StockLibrary
from stock_analysis.domains.valuation import local_reference
from stock_analysis.http import server
from stock_analysis.infrastructure.storage import Database


def test_group_valuation_read_only_and_shared_with_portfolio(tmp_path, monkeypatch):
    db = Database(tmp_path / 'groups.sqlite3')
    db.initialize()
    for code, name in [('601919', '中远海控'), ('01919', '中远海控'), ('600887', '伊利股份')]:
        db.ensure_instrument(code, name)
    library = StockLibrary(db)
    first = library.change({'action': 'create', 'name': '持仓'})['groups'][0]['id']
    second = library.change({'action': 'create', 'name': '关注'})['groups'][1]['id']
    third = library.change({'action': 'create', 'name': '空组'})['groups'][2]['id']
    library.change({'action': 'membership', 'id': first, 'codes': ['601919', '01919'], 'add': True})
    library.change({'action': 'membership', 'id': second, 'codes': ['601919', '600887'], 'add': True})
    library.change({'action': 'reorder_members', 'id': first, 'codes': ['01919', '601919']})
    library.change({'action': 'visit', 'code': '601919'})
    library.change({'action': 'unfollow', 'codes': ['600887']})

    calls = []

    def stock(reader, code, day, **kwargs):
        assert reader.conn.in_transaction
        calls.append(('sh', code, day))
        return {'valuation': {'pe': {'value': 7.74}}, 'close': 17.52, 'industry': {}}

    def hk(reader, code, day):
        assert reader.conn.in_transaction
        calls.append(('hk', code, day))
        return {'valuation': {'pe': {'value': 5.92}}, 'close': 18.32}

    monkeypatch.setattr(local_reference, 'read_stock_reference', stock)
    monkeypatch.setattr(local_reference, 'read_hk_reference', hk)
    monkeypatch.setattr(app.settings, 'DATABASE_PATH', db.path)
    monkeypatch.setattr(app, '_PORTFOLIO_SERVICES', {})
    monkeypatch.setattr(app, '_LOCAL_REFERENCE_SERVICES', {})
    before = db.path.read_bytes()
    with server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as httpd:
        thread = Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{httpd.server_port}/api/stock-group-valuation'

        def get(query):
            with urlopen(base + '?group=' + query, timeout=5) as response:
                assert response.headers['Cache-Control'] == 'no-store'
                return json.load(response)

        try:
            data = get(f'group:{first}')
            day = data['as_of']
            assert data['rows'] == [
                {'exchange': 'hk', 'code': '01919', 'valuation': {'pe': {'value': 5.92}}},
                {'exchange': 'sh', 'code': '601919', 'valuation': {'pe': {'value': 7.74}}},
            ]
            assert [row['code'] for row in get(f'group:{second}')['rows']] == ['601919']
            assert [row['code'] for row in get('recent')['rows']] == ['601919']
            assert [row['code'] for row in get('all')['rows']] == ['01919', '601919']
            assert get('ungrouped')['rows'] == get(f'group:{third}')['rows'] == []
            portfolio = app.portfolio_service()
            position = {'exchange': 'sh', 'code': '601919', 'asset_type': 'stock'}
            with portfolio._reference_snapshot() as (_, read):
                assert read(position, day)['close'] == 17.52
            assert calls == [('hk', '01919', day), ('sh', '601919', day)]

            with portfolio._reference_snapshot() as (_, read):
                assert read(position, '2020-01-01')['close'] == 17.52
            assert calls[-1] == ('sh', '601919', '2020-01-01')
            for url, code in [(base, 400), (base + '?group=&group=all', 400),
                              (base + '?group=group:999', 404),
                              (Request(base + '?group=all', headers={'Host': 'invalid.test'}), 400)]:
                with pytest.raises(HTTPError) as failure:
                    urlopen(url, timeout=5)
                assert failure.value.code == code
                failure.value.close()
            assert db.path.read_bytes() == before

            cache = portfolio.reference_cache
            app._clear_runtime_services()
            assert app.portfolio_service().reference_cache is not cache
            get(f'group:{second}')
            assert calls[-1] == ('sh', '601919', day)
        finally:
            httpd.shutdown()
            thread.join(timeout=5)


def test_old_reader_cannot_repopulate_current_reference_cache(tmp_path):
    db = Database(tmp_path / 'groups.sqlite3')
    db.initialize()
    cache = local_reference.LocalReferenceCache()
    key = ('sh', '601919', '2026-12-01')
    with db.connection() as conn:
        old_revision = cache.revision(conn)
    cache.read(old_revision, key, lambda: {'pe': 7})
    db.ensure_instrument('601919')
    with db.connection() as conn:
        new_revision = cache.revision(conn)
    assert new_revision > old_revision
    assert cache.read(new_revision, key, lambda: {'pe': 8}) == {'pe': 8}
    assert cache.read(old_revision, key, lambda: {'pe': 7}) == {'pe': 7}
    assert cache.read(new_revision, key, lambda: {'pe': 0}) == {'pe': 8}
