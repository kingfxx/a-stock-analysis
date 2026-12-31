"""Exercise the NAS controller without exposing a network listener or using real data."""
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from stock_analysis import application, runtime
from stock_analysis.container_control import ContainerControl
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.runtime_settings import RuntimeSettings
from stock_analysis.infrastructure.storage import Database, instance_lock
from stock_analysis.maintenance.database_restore import RequestGate, RestoreManager
from stock_analysis.maintenance.runtime_activity import cancel_collections, release_blocker


def listener(tmp_path, activity=lambda: '', cancel=lambda: None):
    db = tmp_path / 'test.sqlite3'
    db.touch()
    control = ContainerControl(lambda: None, cancel)
    gate = RequestGate(stopping=lambda: control.terminating)
    stopped = Event()
    server = SimpleNamespace(database_path=db, request_gate=gate, service_actions=lambda: None,
                             source_archive=SimpleNamespace(worker=None), shutdown=stopped.set,
                             scheduler=None, expect_scheduler=False,
                             restore_manager=SimpleNamespace(pending=None, state={}))
    control.bind(server, activity)
    assert control.command('live') == 'ok' and control.command('ready') == 'unavailable'
    server.service_actions()
    return control, server, stopped


def test_activity_does_not_freeze_or_authorize_a_later_stop(tmp_path):
    control, server, _ = listener(tmp_path)
    assert json.loads(control.command('activity'))['status'] == 'idle'
    assert server.request_gate.enter(background=True)
    assert json.loads(control.command('activity'))['reason'] == 'request'
    assert control.command('freeze') == 'request'
    server.request_gate.leave(background=True)
    control.activity_check = lambda: 'collection'
    assert json.loads(control.command('activity'))['reason'] == 'collection'
    assert control.command('freeze') == 'collection'
    assert not server.request_gate.blocked


def test_concurrent_admission_denied_through_release(tmp_path):
    checking, proceed = Event(), Event()
    def check():
        checking.set()
        assert proceed.wait(3)
        return ''
    control, server, stopped = listener(tmp_path, check)
    results = []
    worker = Thread(target=lambda: results.append(control.command('freeze')))
    worker.start()
    gate = server.request_gate
    try:
        assert checking.wait(3)
        assert not gate.enter() and not gate.enter(background=True)
    finally:
        proceed.set()
        worker.join(4)
    assert results == ['ok'] and not gate.enter()
    assert control.command('ready') == 'unavailable'
    assert control.command('resume') == 'ok'
    assert gate.enter() and control.command('freeze') == 'request'
    gate.leave()
    assert control.command('freeze') == 'ok'
    control.terminate()
    assert control.command('resume') == 'not-frozen'
    server.service_actions()
    assert stopped.wait(2) and not gate.enter()


def test_mount_scheduler_and_maintenance_states(tmp_path, capsys):
    control, server, _ = listener(tmp_path)
    assert control.command('ready') == 'ok'
    server.expect_scheduler = True
    server.scheduler = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False), stop_event=Event())
    assert control.command('ready') == 'unavailable'
    server.scheduler.thread.is_alive = lambda: True
    assert control.command('ready') == 'ok'
    server.scheduler.stop_event.set()
    assert control.command('ready') == 'unavailable'
    server.scheduler, server.expect_scheduler = None, False
    server.restore_manager.pending = {'token': 'private'}
    assert control.command('freeze') == 'restore'
    server.restore_manager.pending = None
    server.request_gate.blocked = True
    assert control.command('freeze') == 'maintenance'
    server.request_gate.blocked = False
    server.source_archive.worker = SimpleNamespace(is_alive=lambda: True)
    assert control.command('freeze') == 'archive'
    server.source_archive.worker = None
    control.activity_check = lambda: (_ for _ in ()).throw(OSError('private path'))
    assert control.command('freeze') == 'unavailable'
    assert not server.request_gate.blocked
    server.database_path.rename(tmp_path / 'previous')
    server.database_path.touch()
    for _ in range(4):
        assert control.command('ready') == 'unavailable'
    output = capsys.readouterr().out
    assert 'private' not in output and output.count('连续三次') == 1


def test_repeated_term_drains_requests_before_shutdown(tmp_path):
    cancelled = []
    control, server, stopped = listener(tmp_path, cancel=lambda: cancelled.append(1))
    gate = server.request_gate
    assert gate.enter()
    control.terminate()
    control.terminate()
    assert not gate.enter()
    server.service_actions()
    server.service_actions()
    assert cancelled == [1] and not stopped.is_set()
    gate.leave()
    server.service_actions()
    assert stopped.wait(2)
    assert len(cancelled) == 2 and gate.blocked


def test_worker_and_backup_locks_and_cancel(tmp_path):
    db = Database(tmp_path / 'data.sqlite3')
    db.initialize()
    for name, expected in [('stock-workers', 'worker'), ('automatic-backup', 'backup')]:
        with process_lock(db.path, name):
            assert release_blocker(db) == expected
    assert not release_blocker(db)
    with db.connection(write=True) as conn:
        for status in ('complete', 'running'):
            conn.execute("INSERT INTO collection_operations(operation_id,status,started_at) VALUES (?,?,?)",
                         (status, status, '2026-01-01'))
    assert release_blocker(db) == 'collection'
    cancel_collections(db)
    with db.connection() as conn:
        assert dict(conn.execute('SELECT status,cancel_requested FROM collection_operations')) == {
            'complete': 0, 'running': 1}


@pytest.mark.parametrize('stop_when', ['startup', 'restore', 'rebound'])
def test_startup_restore_and_rebind(tmp_path, monkeypatch, stop_when, capsys):
    policy = RuntimeSettings('nas', False, False, False, False)
    monkeypatch.setattr(application, 'runtime_settings', lambda: policy)
    monkeypatch.setattr(application, 'LOCAL_SESSION_TOKEN', 'previous')
    monkeypatch.setattr(application, '_PORTFOLIO_SERVICES', {'previous': object()})
    db = Database(tmp_path / 'test.sqlite3')
    db.initialize()
    db.backup(tmp_path / 'backups' / 'empty.sqlite3')
    db.ensure_instrument('600000', 'sample')
    provider_state = ('cninfo', '2027-01-02T00:00:00+00:00', 'HTTP 429', 1, '{"count":2}', '2026-12-31T00:00:00+00:00')
    with db.connection(write=True) as conn:
        conn.execute('INSERT INTO collection_provider_state VALUES(?,?,?,?,?,?)', provider_state)
    seen, closed = [], []
    control = ContainerControl(lambda: None, lambda: None)
    original = RestoreManager.execute

    def execute(manager):
        assert control.command('ready') == 'unavailable'
        if stop_when == 'restore':
            control.terminate()
        return original(manager)

    def initialize(database, skip_legacy, *, integrity, prepared):
        assert skip_legacy and integrity and prepared is None
        database.initialize()
        if stop_when == 'startup':
            control.terminate()

    class Listener:
        def __init__(self, address, handler):
            assert address == ('0.0.0.0', 8768)
            seen.append(self)

        def service_actions(self):
            pass

        def serve_forever(self):
            self.service_actions()
            assert self.nas_isolated and not self.scheduler
            assert control.command('ready') == 'ok'
            if len(seen) == 1:
                manager = self.restore_manager
                preview = manager.prepare({'backup': 'empty.sqlite3'})
                assert self.request_gate.enter()
                manager.schedule({'token': preview['token'], 'confirm': '恢复'}, self.request_gate)
                self.request_gate.leave()
                assert control.command('freeze') == 'restore'
            else:
                assert control.server is self and self is not seen[0]
                assert self.restore_manager.state['phase'] == 'complete'

        def server_close(self):
            closed.append(self)

    monkeypatch.setattr(RestoreManager, 'execute', execute)
    runtime.run_server(8768, False, database_path=db.path, handler=None, server_factory=Listener,
                       initialize=initialize, activity_check=lambda: False, open_url=pytest.fail,
                       management_factory=lambda _: SimpleNamespace(recover=lambda: None),
                       clear_state=application._clear_runtime_services, control=control, policy=policy,
                       nas_check=lambda path: db.validate_existing())
    assert seen == closed and len(seen) == (2 if stop_when == 'rebound' else 1)
    logs = capsys.readouterr().out
    assert logs.count('初始化结束') == len(seen)
    assert logs.count('个股搜索索引准备') == len(seen)
    assert '等待个股工作锁' in logs
    with instance_lock(db.path):
        assert db.check()['instruments'] == int(stop_when == 'startup')
        with db.connection() as conn:
            assert tuple(conn.execute('SELECT * FROM collection_provider_state').fetchone()) == provider_state
    if stop_when != 'startup':
        assert not application._PORTFOLIO_SERVICES and application.LOCAL_SESSION_TOKEN != 'previous'


def test_startup_timings_are_scoped_and_separate_database_checks(tmp_path, capsys):
    from stock_analysis.infrastructure.startup_timing import startup_timing, checkpoint
    db = Database(tmp_path / 'startup.sqlite3')
    with startup_timing(True):
        db.initialize()
        db.check()
    logs = capsys.readouterr().out
    labels = ['初始化 foreign_key_check', '个股搜索索引准备', 'SQLite integrity_check',
              '完整性校验 foreign_key_check', '复权价格版本及覆盖检查', '初始化结束']
    positions = [logs.index(label) for label in labels]
    assert positions == sorted(positions)
    assert all(label not in logs for label in ('融资字段校验', '财务 JSON 校验', '指数行情存储校验'))
    assert '[NAS启动] +' in logs and '累计' in logs and str(tmp_path) not in logs
    with startup_timing(False):
        db.check()
    assert not capsys.readouterr().out
    with pytest.raises(ValueError):
        with startup_timing(True):
            raise ValueError('original')
    checkpoint('outside')
    output = capsys.readouterr().out
    assert '初始化中断' in output and 'outside' not in output

def test_image_smoke_distinguishes_main_database_checks_by_startup_path():
    from deploy.nas.tools.smoke import verify_startup

    def startup(*stages):
        return ''.join(f'investment-1  | [NAS启动] +0.001s 累计 0.002s  {stage}\n' for stage in stages)

    conservative = startup('保守启动（无正常退出凭据）', '初始化 foreign_key_check',
                           'SQLite integrity_check', '数据库检查收尾', '个股采集恢复', '初始化结束')
    normal = startup('正常启动（已确认上次正常退出）', '初始化 foreign_key_check', '数据库检查收尾',
                     'SQLite 备份复制完成，开始副本校验', 'SQLite integrity_check', '完整性校验 foreign_key_check',
                     '备份副本校验结束', '个股采集恢复', '初始化结束')
    crash_without_integrity = startup('保守启动（退出凭据无效或文件身份无法确认）',
                                      '初始化 foreign_key_check', '数据库检查收尾',
                                      '个股采集恢复', '初始化结束')
    verify_startup(conservative, conservative=True)
    verify_startup(conservative + normal, conservative=False)
    with pytest.raises(RuntimeError, match='完整性检查次数'):
        verify_startup(conservative + crash_without_integrity, conservative=True)
    with pytest.raises(RuntimeError, match='启动路径不符'):
        verify_startup(conservative, conservative=False)
    with pytest.raises(RuntimeError, match='专项校验'):
        verify_startup(normal + startup('财务 JSON 校验'), conservative=False)
