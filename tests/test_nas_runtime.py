"""NAS rehearsal uses temporary volumes, no real network, sources or model."""
from email.message import Message
from types import SimpleNamespace
from uuid import uuid4

import pytest

from deploy.nas.tools import nas
from stock_analysis import application as app, runtime
from stock_analysis.collection import daily_worker
from stock_analysis.collection.collection import RequestCollector
from stock_analysis.domains.research.ai.ai_provider import ChatGPTProvider, ProviderError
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
    for key in ("SCHEDULES", "MODELS", "LEGACY_IMPORT"):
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
    handler.path = base + "run"
    assert not access.admit(handler, handler.path, "POST", False)
    assert replies.pop() == 401
    headers["Cookie"] = f"{COOKIE}=synthetic"
    for action, allowed in (("run", collection), ("cancel", collection), ("schedule", schedules),
                            ("rate-limit", False)):
        handler.path = base + action
        assert access.admit(handler, handler.path, "POST", False) == allowed
    headers.replace_header("Origin", "https://other.test")
    handler.path = base + "run"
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
        with db.connection(write=True) as conn:
            conn.execute("PRAGMA application_id=0")
        with pytest.raises(StorageError, match="Not an A-stock"):
            server.serve(8766, nas_check=volumes.check)
    finally:
        app._clear_runtime_services()
