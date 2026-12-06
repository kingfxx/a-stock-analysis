"""Focused offline checks for preview calculations and its read-only HTTP boundary."""
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from stock_analysis.domains.financials.company_preview_metrics import build_series, flow_value
from stock_analysis.domains.industries.company_preview import read_company_preview
from stock_analysis.infrastructure.app_settings import AppSettings
from stock_analysis.infrastructure.storage import Database, SyncKey, SyncResult, utc_now
from stock_analysis.domains.stocks.data_service import StockDataService
from stock_analysis.domains.industries.industry_service import IndustryService
from industry_financial_fixture import publish_financials
from test_industries import fixture_bundle
from test_http_source_boundaries import protocol_server
from stock_analysis.domains.financials.company_preview_dividends import annual_dividend_plans, previous_year_yield


def dividend_records(year, mid='10派5.60元(含税)', annual='10派4.40元(含税)'):
    return [{'report_date': str(year) + end, 'assigndscrpt': text, 'payyear': str(year)}
            for end, text in [('-03-31', None), ('-06-30', mid), ('-09-30', None), ('-12-31', annual)]]


def test_annual_plans_sum_distinct_periods_and_deduplicate_same_period():
    rows = dividend_records(2025, '10派5.00元(含税)', '10派5.00元(含税)')
    years = annual_dividend_plans(rows + [rows[1]])
    assert years['2025']['total_per_share'] == 1
    assert len(years['2025']['plans']) == 4
    assert previous_year_yield(years, '2026-06-30', 20) == 5
    assert previous_year_yield(years, '2025-12-31', 20) is None


def test_annual_plans_missing_conflicting_unknown_and_explicit_zero():
    assert annual_dividend_plans(dividend_records(2025)[:-1])['2025']['total_per_share'] is None
    assert annual_dividend_plans(dividend_records(2025, mid=None))['2025']['total_per_share'] is None
    assert annual_dividend_plans(dividend_records(2025, annual='全年合计10派10元'))['2025']['total_per_share'] is None
    rows = dividend_records(2025)
    assert annual_dividend_plans(rows + [{**rows[-1], 'assigndscrpt': '10派8.00元'}])['2025']['total_per_share'] is None
    zero = annual_dividend_plans(dividend_records(2025, '不分配不转增', '10派0.00元(含税)'))
    assert zero['2025']['total_per_share'] == 0 and previous_year_yield(zero, '2026-06-30', 20) == 0
    assert previous_year_yield(zero, '2026-06-30', 0) is None


def test_annual_dividend_share_changes_are_not_mixed():
    changed = annual_dividend_plans(dividend_records(2025, annual='10转4股派4.00元(含税)'))
    assert changed['2025']['total_per_share'] is None
    years = annual_dividend_plans(dividend_records(2025) + dividend_records(2026, mid='10送2转1派1.00元'))
    assert previous_year_yield(years, '2026-03-31', 20) == 5
    assert previous_year_yield(years, '2026-06-30', 20) is None


def test_annual_dividend_previous_year_and_quarter_price_in_all_modes():
    years = annual_dividend_plans(dividend_records(2024, '不分配不转增', '10派20.00元') + dividend_records(2025))
    market = {'2025-12-31': {'price': 10}, '2026-03-31': {'price': 20},
              '2026-06-30': {'price': 25}, '2026-12-31': {'price': 50}}
    for mode in ('quarter', 'ytd', 'ttm', 'annual'):
        rows = {r['period']: r['values'] for r in build_series({}, market, mode, years)}
        assert rows['2025-12-31']['annual_dividend_yield'] == 20
        assert rows['2026-12-31']['annual_dividend_yield'] == 2
        if mode != 'annual':
            assert rows['2026-03-31']['annual_dividend_yield'] == 5
            assert rows['2026-06-30']['annual_dividend_yield'] == 4
            assert rows['2026-09-30']['annual_dividend_yield'] is None


@pytest.mark.parametrize('mode,expected', [('quarter', 60), ('ytd', 100), ('ttm', 240), ('annual', 100)])
def test_period_calculation(mode, expected):
    facts = {p: {'revenue': v} for p, v in [('2024-06-30', 80), ('2024-12-31', 220),
                                          ('2025-03-31', 40), ('2025-06-30', 100)]}
    assert flow_value(facts, '2025-06-30', 'revenue', mode) == expected
    assert flow_value(facts, '2025-03-31', 'revenue', 'quarter') == 40
    assert flow_value(facts, '2024-12-31', 'revenue', 'quarter') is None
    assert all(r['period'].endswith('12-31') for r in build_series(facts, {}, 'annual'))


def test_ratios_balances_gaps_and_missing():
    facts = {'2024-03-31': {'revenue': 0, 'profit': -1},
             '2025-03-31': {'revenue': 100, 'profit': 0, 'capex': -2, 'operating_cash_flow': 0,
                            'margin_revenue': 80, 'cost': 60, 'net_profit': 8, 'roe': 3, 'net_assets': 500}}
    rows = {r['period']: r['values'] for r in build_series(facts, {'2025-06-30': {'market_cap': 900}}, 'quarter')}
    row = rows['2025-03-31']
    assert row['revenue_growth'] is None and row['profit_growth'] is None
    assert row['profit'] == 0 and row['free_cash_flow'] == 2
    assert row['gross_margin'] == 25 and row['net_margin'] == 10
    assert row['roe'] == 3 and row['net_assets'] == 500
    assert rows['2024-06-30']['revenue'] is None
    assert rows['2025-06-30']['market_cap'] == 900 and rows['2025-06-30']['profit'] is None
    ttm = {r['period']: r['values'] for r in build_series(facts, {}, 'ttm')}
    assert ttm['2025-03-31']['revenue'] is None and ttm['2025-03-31']['roe'] == 3


def test_pure_module_does_not_import_io():
    result = subprocess.run([sys.executable, '-c',
        "import sys; from stock_analysis.domains.financials.company_preview_metrics import build_series; "
        "assert build_series({}, {}, 'ttm') == []; "
        "assert not {'sqlite3','requests','stock_analysis.application'} & set(sys.modules)"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_valuation_snapshots_are_point_values_in_all_modes():
    market = {'2024-12-31': {'pe_ttm': -2, 'pb_mrq': 0},
              '2025-03-31': {'pe_ttm': 8, 'pb_mrq': 1.5},
              '2025-06-30': {'pe_ttm': None, 'pb_mrq': -1},
              '2025-12-31': {'pe_ttm': 10, 'pb_mrq': 2}}
    for mode in ('quarter', 'ytd', 'ttm', 'annual'):
        rows = {r['period']: r['values'] for r in build_series({}, market, mode)}
        for period, values in rows.items():
            assert values['pe_ttm'] == market.get(period, {}).get('pe_ttm')
            assert values['pb_mrq'] == market.get(period, {}).get('pb_mrq')
        assert rows['2024-12-31']['pe_ttm'] == -2 and rows['2024-12-31']['pb_mrq'] == 0


@pytest.fixture
def preview_db(tmp_path):
    db = Database(tmp_path / 'preview.sqlite3'); db.initialize()
    bundle = fixture_bundle()
    IndustryService(db).import_bundle({**bundle, 'financials': []}, capture_local=False)
    publish_financials(db, bundle['financials'])
    with db.connection(write=True) as conn:
        conn.execute('UPDATE market_financial_income SET total_profit=10,income_tax=2,operate_cost=5')
        conn.execute('UPDATE market_financial_balance SET total_assets=100,total_liabilities=40')
        conn.execute('UPDATE market_financial_cashflow SET netcash_operate=0,construct_long_asset=0,sales_services=20')
    return db


def test_query_financial_classification_and_sources(preview_db, monkeypatch):
    import requests
    def forbidden(*args, **kwargs):
        pytest.fail('Preview must not request external data')
    monkeypatch.setattr(requests.Session, 'request', forbidden)
    db = preview_db
    before = db.path.read_bytes()
    data = read_company_preview(db, '300750', 'ytd')
    row = data['rows'][-1]['values']
    assert row['net_assets'] == 60 and row['net_margin'] == pytest.approx(8 / 15 * 100)
    assert row['free_cash_flow'] == 0
    assert row['debt_asset_ratio'] == 40 and row['interest_bearing_debt_ratio'] is None
    assert data['sources']['2025-06-30']['income']['source_id']
    assert len(data['metrics']) == 20
    assert before == db.path.read_bytes()  # No instrument, recent visit, task or cache write.
    with db.connection(write=True) as conn:
        conn.execute("UPDATE sw_industries SET name='银行' WHERE level=1")
    bank = read_company_preview(db, '300750')
    assert bank['financial_company'] and len(bank['metrics']) == 16
    assert 'free_cash_flow' not in bank['rows'][-1]['values']
    with db.connection(write=True) as conn:
        conn.execute('UPDATE sw_memberships SET industry_code=NULL')
    unknown = read_company_preview(db, '300750', 'ytd')
    assert not unknown['classification_known'] and unknown['rows'][-1]['values']['gross_margin'] is None


def test_preview_interest_bearing_debt_ratio_uses_same_period_saved_statements(preview_db):
    from test_statements import raw, save

    period = '2025-06-30'
    balance = raw('fzb', {'TOTASSET': 200, 'SHORTTERMBORR': 0, 'LONGBORR': 20})
    key_indicators = raw('fzb', {'TOTASSET': 400, 'SHORTTERMBORR': 30, 'LEASELIAB': 10})
    save(preview_db, 'fzb', {period: balance}, code='300750')
    save(preview_db, 'gjzb', {period: key_indicators}, code='300750')

    for mode in ('quarter', 'ytd', 'ttm'):
        data = read_company_preview(preview_db, '300750', mode)
        rows = {row['period']: row['values'] for row in data['rows']}
        assert rows[period]['debt_asset_ratio'] == 40
        assert rows[period]['interest_bearing_debt_ratio'] == 15
        assert all(row['interest_bearing_debt_ratio'] is None for p, row in rows.items() if p != period)
        source = data['sources'][period]['interest_bearing_debt_ratio']
        assert source['reports']['fzb']['content_hash']
        assert source['calculation']['inputs'][0]['partial']


def test_latest_publication_and_exchange_are_not_blended(preview_db):
    with preview_db.connection(write=True) as conn:
        row = dict(conn.execute("SELECT * FROM market_financial_income WHERE security_code='300750' AND report_date='2025-06-30' AND is_latest=1").fetchone())
        conn.execute('UPDATE market_financial_income SET is_latest=0 WHERE id=?', (row.pop('id'),))
        row.update(version=row['version'] + 1, total_operate_income=90, parent_netprofit=-4)
        conn.execute('INSERT INTO market_financial_income (' + ','.join(row) + ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))
    data = read_company_preview(preview_db, '300750', 'ytd')
    assert data['rows'][-1]['values']['revenue'] == 90
    assert data['rows'][-1]['values']['profit'] == -4
    with preview_db.connection(write=True) as conn:
        conn.execute("UPDATE market_financial_income SET exchange='sh' WHERE security_code='300750' AND report_date='2024-06-30' AND is_latest=1")
    with pytest.raises(ValueError, match='交易所不唯一'):
        read_company_preview(preview_db, '300750')


def test_valuation_source_priority_is_per_field_and_does_not_recalculate(preview_db):
    from stock_analysis.collection.collection import begin_batch, archive_source, finish_batch
    from stock_analysis.domains.market import market_trade_snapshot as snapshots
    sources = {}
    for definition, pe, pb in [('historical-composite-v1', 99, 4),
                               ('historical-suspended-preclose-v1', 3, 0),
                               ('em-valueanalysis-v1', -2, None)]:
        raw = {field: None for field in snapshots.FIELDS}
        raw.update(SECURITY_CODE='300750', SECUCODE='300750.SZ', TRADE_DATE='2025-12-31',
                   TOTAL_MARKET_CAP=1000, TOTAL_SHARES=100, CLOSE_PRICE=10, PE_TTM=pe, PB_MRQ=pb)
        batch = begin_batch(preview_db, 'preview-test', snapshots.DATASET, 'eastmoney', start='2025-12-31')
        source = archive_source(preview_db, batch, 'eastmoney', snapshots.DATASET,
                                {'url': 'https://example.test'}, 1, raw=json.dumps(raw).encode())
        sources[definition] = source
        with preview_db.connection(write=True) as conn:
            snapshots.publish(conn, batch, [(snapshots.normalized(raw, '2025-12-31'), source, '2026-10-31')], definition=definition)
        finish_batch(preview_db, batch, 'complete')
    before = preview_db.path.read_bytes()
    result = read_company_preview(preview_db, '300750', 'ytd')
    point = result['market']['2025-12-31']
    assert point['pe_ttm'] == -2 and point['pb_mrq'] == 0
    assert point['pe_ttm_source']['source_id'] == sources['em-valueanalysis-v1']
    assert point['pb_mrq_source']['source_id'] == sources['historical-suspended-preclose-v1']
    assert point['pe_ttm_date'] == point['pb_mrq_date'] == '2025-12-31'
    assert result['rows'][-1]['values']['pe_ttm'] == -2
    assert next(r for r in result['rows'] if r['period'] == '2025-06-30')['values']['pe_ttm'] is None
    assert before == preview_db.path.read_bytes()


def test_preview_reads_audited_snapshot_version_without_special_case(preview_db):
    from stock_analysis.collection.collection import begin_batch, archive_source, finish_batch
    from stock_analysis.domains.market import market_trade_snapshot as snapshots

    raw = {field: None for field in snapshots.FIELDS}
    raw.update(SECURITY_CODE='002594', SECUCODE='002594.SZ', TRADE_DATE='2025-06-30',
               TOTAL_SHARES=5_494_665_855, CLOSE_PRICE=331.91,
               TOTAL_MARKET_CAP=1_823_734_543_933.05)
    batch = begin_batch(preview_db, 'preview-byd-test', snapshots.DATASET, 'eastmoney', start='2025-06-30')
    source = archive_source(preview_db, batch, 'eastmoney', snapshots.DATASET, {'url':'https://example.test'}, 1, raw=json.dumps(raw).encode())
    with preview_db.connection(write=True) as conn:
        snapshots.publish(conn, batch, [(snapshots.normalized(raw, '2025-06-30'), source, '2026-11-01')])
        old = dict(conn.execute('SELECT * FROM market_trade_snapshot').fetchone())
    finish_batch(preview_db, batch, 'complete')
    correction = {'baseline_content_hash':old['content_hash'], 'reason':'半年报期末股本核正；',
                  'original_market_cap':old['total_market_cap'], 'evidence_url':'https://example.test/report'}
    batch2 = begin_batch(preview_db, 'correction', snapshots.DATASET, 'manual_review', start='2025-06-30')
    source2 = archive_source(preview_db, batch2, 'manual_review', snapshots.DATASET, {'snapshot_correction':correction}, 1, raw=b'evidence')
    with preview_db.connection(write=True) as conn:
        snapshots.publish_metric_patch(conn, batch2, ('002594','sz','2025-06-30'),
            {'total_shares':3_039_065_855,'total_market_cap':331.91*3_039_065_855}, source2, '2026-11-01', definition=snapshots.DEFINITION)
    finish_batch(preview_db, batch2, 'complete')
    before = preview_db.path.read_bytes()
    result = read_company_preview(preview_db, '002594', 'ttm')
    point = result['market']['2025-06-30']
    assert point['market_cap'] == pytest.approx(331.91 * 3_039_065_855)
    assert point['cap_source']['source_id'] == source2
    assert any('2025-06-30季末市值已核正' in note for note in result['notes'])
    assert next(r for r in result['rows'] if r['period'] == '2025-06-30')['values']['market_cap'] == pytest.approx(point['market_cap'])
    assert before == preview_db.path.read_bytes()
    with preview_db.connection(write=True) as conn:
        assert snapshots.publish(conn, batch, [(snapshots.normalized(raw, '2025-06-30'), source, '2026-11-01')])['unchanged'] == 1
        raw['PE_TTM'] = 50
        with pytest.raises(ValueError, match='人工核对'):
            snapshots.publish(conn, batch, [(snapshots.normalized(raw, '2025-06-30'), source, '2026-11-01')])
        rows = conn.execute('SELECT version,is_latest,total_shares FROM market_trade_snapshot ORDER BY version').fetchall()
        assert [tuple(r) for r in rows] == [(1,0,5_494_665_855),(2,1,3_039_065_855)]


def test_api_is_read_only_without_stock_or_industry_initialization(preview_db, protocol_server, monkeypatch):
    from stock_analysis import application
    _, session, base = protocol_server
    monkeypatch.setattr(application, 'settings', SimpleNamespace(DATABASE_PATH=preview_db.path))
    def forbidden(*args, **kwargs):
        pytest.fail('Preview must not initialize or invoke the full industry/stock service')
    monkeypatch.setattr(application, 'industry_service', forbidden)
    monkeypatch.setattr(Database, 'initialize', forbidden)
    before = preview_db.path.read_bytes()
    for mode in ('quarter', 'ytd', 'annual', 'ttm'):
        response = session.get(base + '/api/industry-company-preview', params={'code': '300750', 'mode': mode})
        assert response.status_code == 200 and response.json()['mode'] == mode
        assert response.headers['Cache-Control'] == 'no-store'
    for params in ({'code': 'bad'}, {'code': '300750', 'mode': 'bad'}):
        assert session.get(base + '/api/industry-company-preview', params=params).status_code == 400
    assert before == preview_db.path.read_bytes()


def test_stock_lookup_uses_published_stock_data(preview_db, protocol_server, monkeypatch, tmp_path):
    from stock_analysis import application

    _, session, base = protocol_server
    settings = AppSettings(DATABASE_PATH=preview_db.path, CHIP_CACHE=tmp_path/'chips')
    monkeypatch.setattr(application, 'settings', settings)
    monkeypatch.setattr(application, 'data', StockDataService(settings))
    identity = preview_db.ensure_instrument('300750')
    run = preview_db.start_sync(SyncKey(identity, 'shareholders', 'test'),
                               parser_version='test', methodology_version='test')
    preview_db.complete_sync(run, SyncResult(0, no_data=True), lambda conn: None)

    def forbidden(*args, **kwargs):
        pytest.fail('Stock lookup must only read published local data')

    monkeypatch.setattr(Database, 'initialize', forbidden)
    monkeypatch.setattr(application.data, 'page_payload', forbidden)
    monkeypatch.setattr(application, 'stock_collections', forbidden)
    monkeypatch.setattr('stock_analysis.domains.stocks.stock_search.generate_keys', forbidden)

    def lookup(code):
        return session.get(base + '/api/stock-collection', params={'code': code, 'lookup': '1'})

    before = preview_db.path.read_bytes()
    assert lookup('300750').json() == {'code': '300750', 'has_stock_data': False}
    assert lookup('000001').json() == {'code': '000001', 'has_stock_data': False}
    assert lookup('').status_code == lookup('999999').status_code == 400
    with preview_db.connection() as conn:
        name = conn.execute('SELECT name FROM sw_memberships WHERE stock_code=? LIMIT 1', ('300750',)).fetchone()[0]
    assert lookup(name).json() == {'code': '300750', 'has_stock_data': False}
    assert lookup('没有这家测试公司').json() == {'candidates': [], 'more': False}
    assert preview_db.path.read_bytes() == before

    legacy = settings.CHIP_CACHE/'financing'/'000001.json'
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({'records': [{'DATE': '2025-06-30', 'RZYE': 0}]}), encoding='utf-8')
    assert lookup('000001').json()['has_stock_data'] is True

    run = preview_db.start_sync(SyncKey(identity, 'shareholders', 'test'),
                               parser_version='test', methodology_version='test')
    day = '2025-06-30'
    preview_db.complete_sync(run, SyncResult(1, day, day, day), lambda conn: conn.execute(
        "INSERT INTO shareholder_observations VALUES (?,'test','1','2025-06-30',NULL,'total',123,'{}','hash',?,?)",
        (identity, utc_now(), run)))
    before = preview_db.path.read_bytes()
    assert lookup('300750').json() == {'code': '300750', 'has_stock_data': True}
    assert preview_db.path.read_bytes() == before


def test_stock_name_lookup_keeps_ambiguous_markets_and_exact_names(preview_db):
    from stock_analysis.domains.stocks.stock_lookup import lookup_stocks

    preview_db.ensure_instrument('01919', '中远海控')
    preview_db.ensure_instrument('601919', '中远海控')
    preview_db.ensure_instrument('600026', '中远海能')
    exact = lookup_stocks(preview_db, ' 中远海控 ')
    assert {row['code'] for row in exact} == {'01919', '601919'}
    assert {row['exchange'] for row in exact} == {'hk', 'sh'}
    assert {row['code'] for row in lookup_stocks(preview_db, '中远海')} >= {'01919', '601919', '600026'}
    assert lookup_stocks(preview_db, 'hk01919') == [{'exchange': 'hk', 'code': '01919'}]
