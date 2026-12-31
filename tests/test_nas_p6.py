"""Linux acceptance with synthetic state and archived public image specimens."""
from datetime import datetime
from functools import partial
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest

from stock_analysis import application as app
from stock_analysis.domains.research.assessment.analysis_repository import AnalysisRepository
from stock_analysis.domains.research.assessment.business_judgment import OUTPUT_VERSION as BUSINESS_VERSION
from stock_analysis.domains.research.reports.company_report_service import CompanyReportService
from stock_analysis.domains.research.reports import research_reports
from stock_analysis.domains.research.sectors.shipping import shipping_ocr
from stock_analysis.http.nas_access import COOKIE, NasAccess, NasUnixServer
from stock_analysis.http.routes import research
from stock_analysis.http.server import Handler
from stock_analysis.infrastructure.storage import Database

from stock_analysis.collection.collection import ProviderBlocked
from test_collection_provider_pacing import Response, call, setup
from nas_pdf_fixture import synthetic_pdf


pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='P6 Docker acceptance')
FIXTURES = Path(__file__).parent / 'fixtures' / 'shipping'


def test_saved_cooldown_survives_process_restart_without_contacting_source(tmp_path, monkeypatch):
    monkeypatch.setattr('stock_analysis.collection.collection.require_collection', lambda: None)
    root = tmp_path / 'primary'
    _, batch, clock, session, collector = setup(
        root, responses=[Response(429, headers={'Retry-After': '7200'})])
    with pytest.raises(ProviderBlocked):
        call(collector, batch)
    assert len(session.calls) == 1
    assert datetime.fromisoformat(collector.state('cninfo')['cooldown_until']).timestamp() == clock.value + 7200
    script = """
import sys
from stock_analysis.collection import collection
from test_collection_provider_pacing import Response, call, setup
from nas_pdf_fixture import synthetic_pdf
from pathlib import Path

collection.require_collection = lambda: None
_, batch, _, session, collector = setup(Path(sys.argv[1]), responses=[Response()])
try:
    call(collector, batch)
except collection.ProviderBlocked:
    assert sys.argv[2] == 'blocked'
    assert session.calls == []
else:
    assert sys.argv[2] == 'allowed'
    assert len(session.calls) == 1
"""
    for path, expectation in ((root, 'blocked'), (tmp_path / 'independent', 'allowed')):
        proc = subprocess.run([sys.executable, '-c', script, str(path), expectation], check=False,
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr


def test_linux_ocr_matches_archived_rows_and_rejects_ambiguous_sample(monkeypatch):
    def unexpected_windows_ocr(*args):
        pytest.fail('Linux must not invoke Windows OCR')

    monkeypatch.setattr(shipping_ocr, 'recognize_native', unexpected_windows_ocr)
    expected = json.loads((FIXTURES / '2026-08-rows.json').read_text(encoding='utf-8'))
    rows, evidence = shipping_ocr.extract_month_table((FIXTURES / '2026-08.png').read_bytes(), '2026-08')
    assert rows == expected
    assert evidence['model_hashes'] and not evidence['native_labels']
    with pytest.raises(ValueError, match='航线不确定或有冲突，留待核验'):
        shipping_ocr.extract_month_table((FIXTURES / '2026-09.png').read_bytes(), '2026-09')


def test_authenticated_nas_manages_ai_history_without_models(tmp_path, monkeypatch):
    db = Database(app.settings.DATABASE_PATH)
    db.initialize()
    instrument = db.ensure_instrument('600900')
    source = tmp_path / 'synthetic.pdf'
    synthetic_pdf(source)
    reports = CompanyReportService(db)
    document = reports.import_report('600900', '2025-12-31', source, published_on='2026-04-01')
    parsed = reports.parse(document)
    assert parsed['page_count'] == 1 and not parsed['cache_hit']
    assert reports.parse(document)['cache_hit']
    synthetic_pdf(source, '合成公司修订')
    revision = reports.import_report('600900', '2025-12-31', source, published_on='2026-04-02')
    assert revision['supersedes_id'] == document['id'] and revision['content_hash'] != document['content_hash']
    assert reports.parse(revision)['page_count'] == 1

    local_reports = tmp_path / 'research-reports'
    html = local_reports / 'sh600900' / '2026-04-01' / 'report.html'
    html.parent.mkdir(parents=True)
    html.write_text('<title>合成研报</title><p>离线报告</p>', encoding='utf-8')
    monkeypatch.setattr(research, 'list_reports', partial(research_reports.list_reports, root=local_reports))
    monkeypatch.setattr(research, 'resolve_report', partial(research_reports.resolve_report, root=local_reports))
    snapshot = {
        'instrument_id': instrument, 'input': {'evidence': [], 'checklist_items': []}, 'hash': 'fixture',
        'manifest': {}, 'quality': {}, 'captured_at': '2026-12-23T00:00:00Z',
    }
    repo = AnalysisRepository(db)
    saved = {}
    for prefix, version in (('analysis', app.OUTPUT_VERSION), ('business-judgment', BUSINESS_VERSION)):
        run = repo.enqueue(snapshot, uuid4().hex, 'fixture-model', 'synthetic-account',
                           {'version': 'fixture', 'output_version': version})
        assert repo.claim()['id'] == run['id']
        assert repo.transition(run['id'], 'running', 'validating')
        assert repo.transition(run['id'], 'validating', 'succeeded', verdict='limited',
                               result_json='{"items":[],"summary":"合成结果"}', summary='合成结果')
        saved[prefix] = run['id']

    def disabled(*args, **kwargs):
        pytest.fail('NAS history must not initialize generation, report preparation or a model')

    for name in ('ai_service', 'business_service', 'ChatGPTProvider'):
        monkeypatch.setattr(app, name, disabled)
    monkeypatch.setattr(CompanyReportService, 'prepare', disabled)
    path = tmp_path / 'nas.sock'
    origin = 'https://investment.test'
    access = NasAccess(origin, SimpleNamespace(valid=lambda token: token == 'synthetic-session'))

    def request(route, *, authenticated=True, method='GET', command=None):
        headers = {'Host': access.host, 'X-Forwarded-Host': access.host, 'X-Forwarded-Proto': 'https'}
        if authenticated:
            headers['Cookie'] = f'{COOKIE}=synthetic-session'
        if method == 'POST':
            headers.update({'Origin': origin, 'Content-Type': 'application/json'})
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(str(path))
            client = HTTPConnection(access.host)
            client.sock = sock
            client.request(method, route, body=json.dumps(command or {}) if method == 'POST' else None, headers=headers)
            response = client.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if response.headers.get_content_type() == 'application/json' else raw

    with NasUnixServer(path, Handler, access, 8768, tmp_path) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            assert request('/api/analysis?code=600900', authenticated=False)[0] == 401
            status, info = request('/api/ai/status')
            assert status == 200 and info['read_only'] and info['nas_authorization'] and 'session_token' not in info
            for prefix, run_id in saved.items():
                base = f'/api/{prefix}'
                status, overview = request(base + '?code=600900')
                assert status == 200 and overview['read_only'] and overview['report']['id'] == run_id
                assert 'current_snapshot_hash' not in overview
                if prefix == 'analysis':
                    annual = overview['company_reports'][0]
                    assert (annual['state'], annual['version'], annual['published_on']) == ('ready', 'v2', '2026-04-02')
                status, history = request(base + '/history?code=600900')
                assert status == 200 and not history.get('read_only')
                assert [item['id'] for item in history['items']] == [run_id]
                assert request(base + '/runs/' + run_id)[1]['result']['items'] == []
                other, = set(saved.values()) - {run_id}
                assert request(base + '/runs/' + other)[0] == 400
                for route in (base, base + '/runs/' + run_id + '/cancel'):
                    assert request(route, method='POST')[0] == 403
                assert request(base + '/history/delete', method='POST', command={'code': '600900', 'run_ids': [other]})[0] == 400
            for prefix, run_id in saved.items():
                base = f'/api/{prefix}'
                assert request(base + '/history/delete', method='POST', command={'code': '600900', 'run_ids': [run_id]})[0] == 200
                assert request(base + '/history?code=600900')[1]['items'] == []
            assert reports.resolve(revision['relative_path']).is_file()
            for route in ('/api/analysis/prepare', '/api/ai/connect', '/api/ai/preferences'):
                assert request(route, method='POST')[0] == 403
            for route in ('/api/ai/models', '/auth/callback?code=synthetic'):
                assert request(route)[0] == 403
            status, listed = request('/api/research-reports?code=600900')
            assert status == 200 and listed['reports'][0]['title'] == '合成研报'
            assert request(listed['reports'][0]['url'])[0] == 200
        finally:
            server.shutdown()
            worker.join(timeout=5)
