"""NAS rehearsal uses temporary volumes, no real network, sources or model."""
from email.message import Message
import json
import os
import time
from types import SimpleNamespace
from threading import Event
from uuid import uuid4

import pytest
import requests

from deploy.nas.tools import nas
from stock_analysis import application as app, runtime
from stock_analysis.collection import daily_worker
from stock_analysis.collection.collection import RequestCollector
from stock_analysis.domains.research.ai.ai_provider import ChatGPTProvider, PLAN_SCOPE, ProviderError
from stock_analysis.domains.stocks import collection_worker
from stock_analysis.http import server
from stock_analysis.http.nas_access import COOKIE, NasAccess
from stock_analysis.infrastructure import runtime_settings as settings
from stock_analysis.infrastructure.storage import Database, StorageError


def test_container_requires_offline_network_and_explicit_mounts():
    info = "\n".join(f"22 1 8:0 / {target} {mode},relatime - ext4 /dev/test rw"
                     for target, mode in (("/app/data", "rw"), ("/notes", "rw"),
                                          ("/config", "ro"), ("/run/secrets", "ro")))
    nas.check_isolation({"lo"}, info)
    with pytest.raises(RuntimeError, match="network_mode"):
        nas.check_isolation({"lo", "eth0"}, info)
    for bad in (info.replace("/app/data", "/wrong"), info.replace(" ro,", " rw,"),
                info.replace("/notes rw", "/notes ro")):
        with pytest.raises(RuntimeError, match="挂载"):
            nas.check_isolation({"lo"}, bad)
    proxy_info = info + "\n" + "\n".join(
        f"22 1 8:0 / {target} rw,relatime - ext4 /dev/test rw"
        for target in (nas.AUTH_ROOT, nas.PROXY_ROOT))
    nas.check_isolation({"lo", "eth0"}, proxy_info, proxy=True, collection=True)
    for interfaces, proxy in (({"lo"}, True), ({"lo", "eth0"}, False)):
        with pytest.raises(RuntimeError, match="HTTPS"):
            nas.check_isolation(interfaces, proxy_info, proxy=proxy, collection=True)


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("INVESTMENT_MODE", "nas")
    (tmp_path / ".nas-image").touch()
    identity = str(uuid4())
    for name in ("data", "notes", "config", "secrets"):
        (tmp_path / name).mkdir()
        if name != "config":
            (tmp_path / name / ".nas-target").write_text(f"{name}:{identity}")
    (tmp_path / "config/instance-id").write_text(identity)
    return nas.Volumes(tmp_path / "data", tmp_path / "notes", tmp_path / "config", tmp_path / "secrets")


@pytest.mark.parametrize("role", ["data", "notes", "secrets"])
def test_engine_created_empty_mount_is_not_authorized(volumes, role):
    (getattr(volumes, role) / ".nas-target").unlink()
    with pytest.raises(RuntimeError, match=role):
        volumes.provision("create")
    assert not (volumes.data / nas.DEFAULT_DATABASE.name).exists()


def test_mode_must_match_image(volumes, monkeypatch):
    with pytest.raises(RuntimeError):
        server.serve(8766)
    for key in ("SCHEDULES", "LEGACY_IMPORT"):
        with monkeypatch.context() as patch:
            patch.setenv("INVESTMENT_" + key, "1")
            with pytest.raises(RuntimeError):
                settings.runtime_settings()
    for mode in ("desktop", "", "NAS"):
        monkeypatch.setenv("INVESTMENT_MODE", mode)
        with pytest.raises(RuntimeError):
            settings.runtime_settings()
    monkeypatch.delenv("INVESTMENT_MODE")
    with pytest.raises(RuntimeError):
        settings.runtime_settings()
    (settings.PROJECT_ROOT / ".nas-image").unlink()
    assert not settings.runtime_settings().isolated
    monkeypatch.setenv("INVESTMENT_MODE", "nas")
    with pytest.raises(RuntimeError):
        settings.runtime_settings()


def test_nas_collection_opt_in(volumes, monkeypatch):
    assert not settings.runtime_settings().collection
    monkeypatch.setenv("INVESTMENT_COLLECTION", "1")
    settings.require_collection()
    assert not settings.runtime_settings().schedules
    monkeypatch.setenv("INVESTMENT_SCHEDULES", "1")
    policy = settings.runtime_settings()
    assert policy.collection and policy.schedules
    assert not policy.models and not policy.legacy_import
    monkeypatch.setenv("INVESTMENT_COLLECTION", "true")
    with pytest.raises(RuntimeError, match="只能为 0 或 1"):
        settings.runtime_settings()


def test_nas_model_opt_in_requires_proxy_network_and_private_mount(volumes, monkeypatch):
    from stock_analysis.domains.research.ai.nas_credentials import NAS_AI_ROOT

    monkeypatch.setenv('INVESTMENT_MODELS', '1')
    assert settings.runtime_settings().models and not settings.runtime_settings().collection
    mounts = '\n'.join(f'22 1 8:0 / {target} {mode},relatime - ext4 /dev/test rw'
                       for target, mode in (('/app/data', 'rw'), ('/notes', 'rw'), ('/config', 'ro'),
                                            ('/run/secrets', 'ro'), (nas.AUTH_ROOT, 'rw'), (nas.PROXY_ROOT, 'rw')))
    with pytest.raises(RuntimeError, match='挂载'):
        nas.check_isolation({'lo', 'eth0'}, mounts, proxy=True, models=True)
    mounts += f'\n22 1 8:0 / {NAS_AI_ROOT} rw,relatime - ext4 /dev/test rw'
    nas.check_isolation({'lo', 'eth0'}, mounts, proxy=True, models=True)
    with pytest.raises(RuntimeError, match='HTTPS'):
        nas.check_isolation({'lo'}, mounts, proxy=True, models=True)


def test_nas_business_does_not_open_desktop_industry_source(volumes, monkeypatch):
    from stock_analysis.domains.industries import industry_position

    def unexpected_request():
        pytest.fail('NAS should use model web search for this industry evidence')

    monkeypatch.setenv('INVESTMENT_MODELS', '1')
    monkeypatch.setattr(industry_position.requests, 'Session', unexpected_request)
    assert industry_position.collect({'instrument': {'code': '601919'}}, Event()) is None


@pytest.mark.parametrize('models', [False, True])
@pytest.mark.parametrize('collection', [False, True])
def test_research_admission_keeps_nas_cookie_origin_and_endpoint_limits(models, collection):
    access = NasAccess('https://investment.test:8768', SimpleNamespace(valid=lambda token: token == 'synthetic'),
                       models=models, collection=collection)
    headers = Message()
    for name, value in {'Host': access.host, 'X-Forwarded-Host': access.host, 'X-Forwarded-Proto': 'https',
                        'Origin': access.origin, 'Content-Length': '2', 'Content-Type': 'application/json'}.items():
        headers[name] = value
    replies = []
    handler = SimpleNamespace(headers=headers, _ai_reply=lambda data, code: replies.append(code))

    def admit(path, method):
        handler.path = path
        return access.admit(handler, path, method, False)

    assert not admit('/api/analysis', 'POST') and replies.pop() == 401
    assert not admit('/api/analysis/prepare', 'POST') and replies.pop() == 401
    headers['Cookie'] = f'{COOKIE}=synthetic'
    assert admit('/api/ai/models', 'GET') == models
    assert admit('/api/analysis/runs/' + uuid4().hex + '/cancel', 'POST') == models
    assert admit('/api/analysis', 'POST') == models
    assert admit('/api/business-judgment', 'POST') == models
    assert admit('/api/business-judgment/runs/' + uuid4().hex + '/cancel', 'POST') == models
    assert admit('/api/ai/preferences', 'POST') == models
    assert admit('/api/analysis/prepare', 'POST') == (models and collection)
    for path in ('/api/analysis/history/delete', '/api/business-judgment/history/delete'):
        assert admit(path, 'POST')
    for path in ('/api/stock-collection', '/api/shipping-forecast/prepare-report', '/api/aluminum-forecast/refresh-quotes'):
        assert admit(path, 'POST') == collection
    for path in ('/api/ai/connect', '/api/ai/disconnect', '/api/business-judgment/prepare',
                 '/api/industry/refresh', '/api/indices/collect', '/api/indices/cancel', '/api/indices/congestion/schedule',
                 '/api/notes/settings/apply'):
        assert not admit(path, 'POST') and replies.pop() == 403
    assert not admit('/auth/callback', 'GET') and replies.pop() == 403
    headers.replace_header('Origin', 'https://other.test')
    assert not admit('/api/analysis', 'POST') and replies.pop() == 403
    assert not admit('/api/analysis/prepare', 'POST') and replies.pop() == 403
    assert not admit('/api/business-judgment', 'POST') and replies.pop() == 403


def test_nas_maintenance_routes_and_scoped_backup_upload():
    from stock_analysis.maintenance.database_restore import MAX_UPLOAD

    access = NasAccess('https://investment.test', SimpleNamespace(valid=lambda token: token == 'synthetic'))
    origin_headers = {'Host': access.host, 'X-Forwarded-Host': access.host, 'X-Forwarded-Proto': 'https',
                      'Origin': access.origin, 'Cookie': f'{COOKIE}=synthetic'}
    upload = '/api/maintenance/restore/upload'

    def admit(path, content_type='application/json', length=2, **overrides):
        headers = Message()
        for name, value in {**origin_headers, 'Content-Type': content_type,
                            'Content-Length': str(length), **overrides}.items():
            headers[name] = value
        replies = []
        handler = SimpleNamespace(path=path, headers=headers, _ai_reply=lambda data, status: replies.append(status))
        return 200 if access.admit(handler, path, 'POST', False) else replies[0]

    for route in ('compact', 'unfollowed', 'stock-cleanup/preview', 'stock-cleanup/execute',
                  'source-archive/run', 'source-archive/schedule', 'source-archive/restore',
                  'restore/preview', 'restore/confirm', 'restore/cancel'):
        path = '/api/maintenance/' + route
        assert admit(path) == 200
        assert admit(path, Origin='https://other.test') == 403
        assert admit(path, Cookie='') == 401
    assert admit(upload, 'application/octet-stream', MAX_UPLOAD) == 200
    assert admit(upload, 'application/octet-stream', MAX_UPLOAD + 1) == 413
    assert admit(upload, 'application/octet-stream', 16, **{'Transfer-Encoding': 'chunked'}) == 400
    assert admit(upload) == 415
    assert admit('/api/maintenance/restore/preview', 'application/octet-stream', 16) == 415
    assert admit('/api/maintenance/restore/preview', length=8 * 1024**2 + 1) == 413


def test_nas_stock_page_only_starts_single_stock(monkeypatch):
    calls = []
    monkeypatch.setattr(app, 'stock_collections', lambda: SimpleNamespace(start=lambda params, **flags: calls.append((params, flags))))
    handler = server.Handler.__new__(server.Handler)
    handler.server = SimpleNamespace(nas_access=NasAccess('https://investment.test', None, collection=True))
    for initial, mode in ((True, 'incremental'), (False, 'incremental'), (False, 'full')):
        params = {'codes': ['600900'], 'mode': mode}
        handler._command_stock_collection({'initial': initial, 'params': params})
        assert calls[-1] == (params, {'initial': initial})
    with pytest.raises(ValueError, match='一只股票'):
        handler._command_stock_collection({'params': {'codes': ['600900', '601919'], 'mode': 'full'}})
    with pytest.raises(ValueError, match='一只股票'):
        handler._command_stock_collection({'params': {'group_id': 1, 'mode': 'full'}})
    assert len(calls) == 3


def test_nas_manual_checklist_reports_download_cache_refresh_and_cooldown(volumes, monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    from io import BytesIO
    from nas_pdf_fixture import synthetic_pdf
    from stock_analysis.domains.research.reports import nas_report_source
    from stock_analysis.domains.research.reports.company_report_service import CompanyReportService

    monkeypatch.setenv('INVESTMENT_COLLECTION', '1')
    db = Database(volumes.data / 'checklist.sqlite')
    tmp_path = volumes.data
    db.initialize()
    annual = tmp_path / 'annual.pdf'
    interim = tmp_path / 'interim.pdf'
    synthetic_pdf(annual)
    synthetic_pdf(interim, title='2026 半年度报告')
    reports = CompanyReportService(db)
    assert [doc['state'] for doc in reports.cached_documents('600900')] == ['missing', 'missing']
    now = datetime(2026, 12, 31, tzinfo=timezone.utc).timestamp()
    calls = []
    denied = False

    def advance(seconds):
        nonlocal now
        now += seconds

    def response(payload=None, *, status=200, headers=None, body=None):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(payload).encode() if body is None else body
        result.headers.update(headers or {'Content-Type': 'application/json'})
        result._content_consumed = True
        return result

    def fetch(url, **args):
        assert args['allow_redirects'] is False and args['stream'] is True
        calls.append(url)
        if denied:
            reply = response(status=429, headers={'Retry-After': '7200'})
        elif url.endswith('.json'):
            reply = response({'stockList': [{'code': '600900', 'orgId': 'test-id'}]})
        elif url.endswith('/query'):
            half_year = args['data']['searchkey'] == '半年度报告'
            reply = response({'announcements': [{
                'secCode': '600900', 'announcementTitle': '2026半年度报告' if half_year else '2025年度报告',
                'announcementTime': 1787961600000 if half_year else 1775001600000,
                'adjunctUrl': 'interim.pdf' if half_year else 'annual.pdf',
            }]})
        else:
            reply = response(body=(interim if url.endswith('interim.pdf') else annual).read_bytes(),
                             headers={'Content-Type': 'application/pdf'})
        return args['hooks']['response'][0](reply)

    session = SimpleNamespace(get=fetch, post=fetch)
    monkeypatch.setattr(nas_report_source, 'create_data_session', lambda: nullcontext(session))
    monkeypatch.setattr(nas_report_source, 'RequestCollector', lambda db, **kwargs: RequestCollector(
        db, clock=lambda: now, sleep=advance, **kwargs))

    access = NasAccess('https://investment.test', SimpleNamespace(valid=lambda token: token == 'synthetic'),
                       models=True, collection=True)
    monkeypatch.setattr(app, 'ai_service', lambda: SimpleNamespace(db=db, overview=lambda code: {
        'company_reports': reports.cached_documents(code),
    }))

    def request(path, command=None):
        handler = server.Handler.__new__(server.Handler)
        handler.server = SimpleNamespace(nas_access=access)
        handler.path = path
        handler.headers = Message()
        body = json.dumps(command).encode()
        handler.rfile = BytesIO(body)
        for key, value in {'Host': access.host, 'X-Forwarded-Host': access.host, 'X-Forwarded-Proto': 'https',
                           'Cookie': f'{COOKIE}=synthetic', 'Origin': access.origin,
                           'Content-Type': 'application/json', 'Content-Length': str(len(body))}.items():
            handler.headers[key] = value
        replies = []
        handler._ai_reply = lambda data, status=200: replies.append((status, data))
        handler._dispatch('GET' if command is None else 'POST')
        return replies[0]

    assert request('/api/analysis?code=600900')[1]['can_prepare_reports'] is True
    assert not calls
    prepare = '/api/analysis/prepare'
    status, first = request(prepare, {'code': '600900'})
    assert status == 200
    assert not first['cached'] and len(calls) == 5
    assert [doc['state'] for doc in reports.cached_documents('600900')] == ['ready', 'ready']
    assert request(prepare, {'code': '600900'})[1]['cached'] and len(calls) == 5

    synthetic_pdf(annual, company_name='合成公司修订')
    status, refreshed = request(prepare, {'code': '600900', 'refresh': True})
    assert status == 200
    assert len(calls) == 10
    assert refreshed['documents'][0]['supersedes_id'] == first['documents'][0]['id']
    assert refreshed['documents'][1]['id'] == first['documents'][1]['id']
    denied = True
    for _ in range(2):
        status, result = request(prepare, {'code': '600900', 'refresh': True})
        assert status == 503 and '冷却' in result['error']
    assert len(calls) == 11
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM collection_sources WHERE source_system='cninfo' AND file_path IS NOT NULL").fetchone()[0] == 11
        cooldown = conn.execute("SELECT cooldown_until FROM collection_provider_state WHERE source_system='cninfo'").fetchone()[0]
        assert datetime.fromisoformat(cooldown).timestamp() == now + 7200


@pytest.mark.skipif(os.name != 'posix', reason='NAS file permissions require Linux')
def test_nas_oauth_file_reopens_and_persists_refresh(volumes, monkeypatch, tmp_path):
    from stock_analysis.domains.research.ai.nas_credentials import NasCredentials

    monkeypatch.setenv('INVESTMENT_MODELS', '1')
    directory = tmp_path / 'ai-private'
    directory.mkdir(mode=0o700)
    record = dict(client_id='oaiapp_test', subject='account', account_ref='test-account',
                  access_token='first-access', refresh_token='first-refresh', id_token='identity',
                  scopes=[PLAN_SCOPE], expires_at=time.time() - 1)
    store = NasCredentials(directory)
    store.import_session(json.dumps(record).encode())
    assert store.path.stat().st_mode & 0o777 == 0o600
    host = (directory / 'host-id').read_text()

    def unavailable(*args, **kwargs):
        raise requests.ConnectionError('offline')

    provider = ChatGPTProvider(directory, credentials=NasCredentials(directory),
                               session=SimpleNamespace(post=unavailable), retain_on_network_error=True)
    with pytest.raises(ProviderError, match='暂时无法刷新'):
        provider._access()
    assert store.load() == record

    def refresh(url, *, data, timeout):
        assert data['refresh_token'] == 'first-refresh'
        return SimpleNamespace(status_code=200, json=lambda: dict(access_token='next-access',
                               refresh_token='next-refresh', expires_in=3600))

    provider.session.post = refresh
    assert provider._access() == 'next-access'
    restarted = ChatGPTProvider(directory, credentials=NasCredentials(directory), session=SimpleNamespace(post=unavailable))
    assert restarted.status()['plan_authorized']
    assert restarted._access() == 'next-access'
    assert store.load()['refresh_token'] == 'next-refresh'
    assert (directory / 'host-id').read_text() == host
    store.path.chmod(0o644)
    with pytest.raises(ValueError, match='文件权限'):
        store.load()


@pytest.mark.parametrize(("collection", "schedules"), [(False, False), (True, False), (True, True)])
def test_nas_collection_write_paths_require_opt_in_and_session(collection, schedules):
    origin = "https://investment.test:8768"
    access = NasAccess(origin, SimpleNamespace(valid=lambda token: token == "synthetic"),
                       collection=collection, schedules=schedules)
    headers = Message()
    for name, value in {"Host": access.host, "X-Forwarded-Host": access.host, "X-Forwarded-Proto": "https",
                        "Origin": origin, "Content-Length": "2", "Content-Type": "application/json"}.items():
        headers[name] = value
    replies = []
    handler = SimpleNamespace(headers=headers, _ai_reply=lambda data, code: replies.append(code))
    base = "/api/maintenance/collections/"
    for action in ("run", "rate-limit"):
        handler.path = base + action
        assert not access.admit(handler, handler.path, "POST", False)
        assert replies.pop() == 401
    headers["Cookie"] = f"{COOKIE}=synthetic"
    for action, allowed in (("run", collection), ("cancel", collection), ("schedule", schedules),
                            ("rate-limit", collection)):
        handler.path = base + action
        assert access.admit(handler, handler.path, "POST", False) == allowed
    headers.replace_header("Origin", "https://other.test")
    for action in ("run", "rate-limit"):
        handler.path = base + action
        assert not access.admit(handler, handler.path, "POST", False)
        assert replies[-1] == 403


def test_wrong_instance_and_missing_database_fail_closed(volumes):
    path = volumes.data / nas.DEFAULT_DATABASE.name
    with pytest.raises(RuntimeError):
        volumes.check(path)
    assert not path.exists()
    volumes.provision("create")
    with pytest.raises(RuntimeError):
        volumes.provision("create")
    with pytest.raises(RuntimeError):
        volumes.provision("import-sample")
    volumes.check(path)
    with pytest.raises(RuntimeError):
        nas.Volumes(volumes.notes, volumes.data, volumes.config, volumes.secrets).check(path)
    (volumes.config / "instance-id").write_text(str(uuid4()))
    with pytest.raises(RuntimeError):
        volumes.check(path)


def test_sample_needs_valid_existing_database(volumes):
    path = volumes.data / nas.DEFAULT_DATABASE.name
    with pytest.raises(RuntimeError):
        volumes.provision("import-sample")
    path.touch()
    with pytest.raises(RuntimeError):
        volumes.provision("create")
    with pytest.raises(RuntimeError):
        volumes.provision("import-sample")
    Database(path).initialize()
    volumes.provision("import-sample")
    volumes.check(path)
    path.unlink()
    with pytest.raises(RuntimeError):
        server.serve(8766, nas_check=lambda _: volumes.check(path))
    assert not path.exists()


def test_no_transport_or_worker_start(volumes):
    collector = RequestCollector(Database(volumes.data / "test.sqlite3"), session=object())
    with pytest.raises(RuntimeError, match="禁止采集"):
        collector.request(1, "sina", "test", "GET", "https://example.invalid")
    with pytest.raises(RuntimeError, match="禁止采集"):
        collector.invoke(1, "sina", "test", {}, pytest.fail, serialize=str)
    for worker in (collection_worker, daily_worker):
        with pytest.raises(RuntimeError, match="禁止采集"):
            worker.main()
    with pytest.raises(ProviderError):
        ChatGPTProvider(volumes.data)


def test_http_isolation_precedes_special_routes():
    replies = []
    handler = SimpleNamespace(server=SimpleNamespace(nas_isolated=True),
                              _ai_reply=lambda data, code: replies.append(code))
    handler._dispatch = lambda method: server.Handler._dispatch(handler, method)
    for method, path in (("GET", "/api/maintenance/restore/status"), ("GET", "/"),
                         ("PUT", "/api/notes/document"), ("POST", "/api/stocks/initialize")):
        handler.path = path
        getattr(server.Handler, "do_" + method)(handler)
    assert replies == [503] * 4


@pytest.mark.parametrize("schedules", [False, True])
def test_restarts_keep_schedule_and_skip_legacy(volumes, monkeypatch, schedules):
    volumes.provision("create")
    path = volumes.data / nas.DEFAULT_DATABASE.name
    for key, value in (("DATABASE_PATH", path), ("CACHE", volumes.data / "fundamentals"),
                       ("VALUATION_CACHE", volumes.data / "valuation"), ("CHIP_CACHE", volumes.data / "chips")):
        monkeypatch.setattr(app.settings, key, value)
    if schedules:
        monkeypatch.setenv("INVESTMENT_COLLECTION", "1")
        monkeypatch.setenv("INVESTMENT_SCHEDULES", "1")
    starts = []
    cleanups = []
    monkeypatch.setattr(app, "_expire_idle_caches", lambda listener: cleanups.append(listener.request_gate.active))

    class FakeScheduler:
        def __init__(self, *args, **kwargs):
            self.thread = None

        def start(self):
            starts.append(True)

        def close(self):
            pass

    monkeypatch.setattr(runtime, "Scheduler", FakeScheduler)
    monkeypatch.setattr(app.data, "import_p4_legacy", lambda *a: pytest.fail("legacy import"))
    monkeypatch.setattr(app, "ai_service", lambda: pytest.fail("credentials accessed"))
    db = Database(path)
    with db.connection(write=True) as conn:
        conn.execute("""INSERT INTO collection_schedules
            (schedule_id,task_key,enabled,timezone,local_time,updated_at)
            VALUES ('nas-test','indices',1,'Asia/Shanghai','00:00','2026-01-01T00:00:00+08:00')""")
    served = []

    class Listener:
        def __init__(self, address, handler):
            assert address == ("0.0.0.0", 8766)

        def serve_forever(self):
            assert self.nas_isolated
            assert bool(self.scheduler) == schedules
            if not schedules:
                self.request_gate.clock = lambda: float('inf')
                self.service_actions()
                assert self.request_gate.active == 0
            with db.connection() as conn:
                assert conn.execute("SELECT enabled FROM collection_schedules WHERE schedule_id='nas-test'").fetchone()[0]
                assert not conn.execute("SELECT 1 FROM collection_schedule_slots").fetchone()
            served.append(True)

        def server_close(self):
            pass

    monkeypatch.setattr(server, "ThreadingHTTPServer", Listener)
    try:
        for _ in range(2):
            server.serve(8766, nas_check=volumes.check)
            app._clear_runtime_services()
        assert len(served) == 2
        assert len(starts) == (2 if schedules else 0)
        assert cleanups == ([] if schedules else [1, 1])
        with db.connection(write=True) as conn:
            conn.execute("PRAGMA application_id=0")
        with pytest.raises(StorageError, match="Not an A-stock"):
            server.serve(8766, nas_check=volumes.check)
    finally:
        app._clear_runtime_services()
