import os
import sqlite3
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from stock_analysis import application as app
from stock_analysis import runtime
from stock_analysis.domains.financials import financial_storage
from stock_analysis.domains.indices import index_price_codec
from stock_analysis.domains.stocks import financing_storage
from stock_analysis.infrastructure.runtime_settings import RuntimeSettings
from stock_analysis.infrastructure.startup_state import consume_clean_shutdown, record_clean_shutdown
from stock_analysis.infrastructure import storage
from stock_analysis.infrastructure.storage import Database
from stock_analysis.maintenance.database_checks import CheckBusy, DatabaseChecks
from stock_analysis.maintenance.database_restore import RequestGate, RestoreManager
from stock_analysis.runtime_control import RuntimeControl
from test_financing_compaction import legacy
from test_index_prices import point, publish_prices, seed


def run_checks(db, item):
    gate = RequestGate()
    checks = DatabaseChecks(db, gate, worker_active=lambda: False)
    assert gate.enter()
    checks.start(item)
    gate.leave()
    checks.worker.join(5)
    assert not gate.active
    return checks.state()['task']


def test_financing_and_index_manual_format_checks(tmp_path, monkeypatch):
    db, _, _ = legacy(tmp_path, monkeypatch)
    db.initialize()
    batch, source, _ = seed(db)
    with db.connection(write=True) as conn:
        publish_prices(conn, [point(batch, source)])
        conn.execute("UPDATE financing_daily SET retained_fields_json=?", ('{"optional":{"value":null,"run_id":12345}}',))
        conn.execute("UPDATE index_price_observations SET field_lineage_json='[123]'")
    assert db.check()['integrity'] == 'ok'
    assert run_checks(db, 'financing')['items']['financing']['status'] == 'failed'
    task = run_checks(db, 'all')
    assert task['status'] == 'failed'
    assert {item: row['status'] for item, row in task['items'].items()} == {
        'integrity': 'passed', 'foreign_keys': 'passed', 'financing': 'failed',
        'financial_json': 'passed', 'index_prices': 'failed',
    }
    assert run_checks(db, 'index_prices')['items']['index_prices']['status'] == 'failed'


def test_manual_snapshot_admission_and_interrupt(tmp_path, monkeypatch):
    db = Database(tmp_path / 'manual.sqlite3')
    db.initialize()
    gate = RequestGate()
    checks = DatabaseChecks(db, gate, worker_active=lambda: False)
    started = Event()
    resume = Event()
    calls = []

    def scan(conn, *, check_cancelled):
        assert conn.in_transaction
        assert conn.execute('PRAGMA query_only').fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            conn.execute("DELETE FROM instruments")
        calls.append('finance')
        started.set()
        assert resume.wait(5)
        check_cancelled()

    monkeypatch.setattr(financial_storage, 'check_financial_json', scan)
    assert gate.enter()
    checks.start('financial_json')
    gate.leave()
    try:
        assert started.wait(5)
        assert gate.enter()
        with pytest.raises(CheckBusy):
            checks.start('all')
        gate.leave()
        control = RuntimeControl()
        control.phase = 'running'
        control.server = SimpleNamespace(request_gate=gate)
        assert '维护' in control.request_stop()
        assert checks.state()['task']['status'] == 'running'
        abandoned = DatabaseChecks(db, RequestGate(), worker_active=lambda: False)
        assert abandoned.state()['task']['status'] == 'interrupted'
    finally:
        checks.cancel()
        resume.set()
        checks.close()
    assert not gate.active
    assert calls == ['finance']
    assert checks.state()['task']['items']['financial_json']['status'] == 'interrupted'
    reopened = DatabaseChecks(db, gate, worker_active=lambda: False)
    assert reopened.state() == checks.state()
    replacement = db.backup(tmp_path / 'replacement.sqlite3')
    replacement.replace(db.path)
    assert reopened.state()['task'] is None


def test_marker_is_consumed_and_bound_to_file(tmp_path):
    db = Database(tmp_path / 'startup.sqlite3')
    db.initialize()
    record_clean_shutdown(db, db.path.stat())
    assert not consume_clean_shutdown(db)
    assert consume_clean_shutdown(db)
    record_clean_shutdown(db, db.path.stat())
    replacement = db.backup(tmp_path / 'replacement.sqlite3')
    replacement.replace(db.path)
    assert consume_clean_shutdown(db)
    record_clean_shutdown(db, db.path.stat())
    os.utime(db.path, (1, 1))
    assert consume_clean_shutdown(db)
    record_clean_shutdown(db, db.path.stat())
    Path(str(db.path) + '-wal').touch()
    assert consume_clean_shutdown(db)


def test_automatic_paths_execute_zero_specialty_checks(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('automatic path invoked manual scan')

    monkeypatch.setattr(financing_storage, 'check_retained_fields', unexpected)
    monkeypatch.setattr(financial_storage, 'check_financial_json', unexpected)
    monkeypatch.setattr(index_price_codec, 'check_storage', unexpected)
    db, _, _ = legacy(tmp_path, monkeypatch)
    db.initialize()
    monkeypatch.setattr(sys, 'argv', ['storage', 'check', '--database', str(db.path)])
    storage.main()
    db.automatic_backup()
    manager = RestoreManager(db)
    checked = manager.prepare({'backup': manager.list_backups()[0]['name']})
    gate = RequestGate()
    assert gate.enter()
    manager.schedule({'token': checked['token'], 'confirm': '恢复'}, gate)
    assert manager.execute()['phase'] == 'complete'


def test_startup_uses_one_initialization_and_checks_abnormal_exit(tmp_path, monkeypatch):
    path = tmp_path / 'runtime.sqlite3'
    monkeypatch.setattr(app.settings, 'DATABASE_PATH', path)
    monkeypatch.setattr(app.data, '_SERVICES', {})
    monkeypatch.setattr(app, '_INDUSTRY_SERVICES', {})
    monkeypatch.setattr(app, '_AI_SERVICES', {})
    monkeypatch.setattr(Database, 'automatic_backup', lambda self: None)
    sql = []
    real_open = Database._open

    def traced_open(self, *args, **kwargs):
        conn = real_open(self, *args, **kwargs)
        conn.set_trace_callback(sql.append)
        return conn

    monkeypatch.setattr(Database, '_open', traced_open)
    fail = False

    def serve():
        if fail:
            raise KeyboardInterrupt()

    def launch():
        app._clear_runtime_services()
        sql.clear()
        runtime.run_server(
            8768, False, database_path=path, handler=None,
            server_factory=lambda *a: SimpleNamespace(serve_forever=serve, server_close=lambda: None),
            initialize=app._initialize_runtime, activity_check=lambda: False,
            management_factory=app.collection_management, clear_state=app._clear_runtime_services,
            open_url=pytest.fail, policy=RuntimeSettings('desktop', False, False, False, False),
        )
        return (sql.count('PRAGMA foreign_key_check'), sql.count('PRAGMA integrity_check'))

    assert launch()[1] >= 1  # new data includes the v4 migration's own validation
    assert launch() == (1, 0)
    fail = True
    assert launch() == (1, 0)
    fail = False
    assert launch() == (1, 1)

def test_nas_prepared_migration_is_reused_before_serving(tmp_path, monkeypatch):
    from stock_analysis.container_control import ContainerControl
    from stock_analysis.maintenance.nas_upgrade import prepare

    db, _, _ = legacy(tmp_path, monkeypatch)
    monkeypatch.setattr(app.settings, 'DATABASE_PATH', db.path)
    monkeypatch.setattr(app.data, '_SERVICES', {})
    monkeypatch.setattr(app, '_AI_SERVICES', {})
    monkeypatch.setattr(app, '_INDUSTRY_SERVICES', {})
    monkeypatch.setattr(Database, 'automatic_backup', lambda self: None)
    marker = tmp_path / 'release-hold'
    marker.write_text('a' * 32, encoding='ascii')
    control = ContainerControl(lambda: None, lambda: None,
                               release_held=marker.exists, prepare_release=lambda database: prepare(database, marker, 'test'))
    events = []
    real_initialize = Database.initialize

    def count_initialize(self, **kwargs):
        events.append('initialize')
        return real_initialize(self, **kwargs)

    monkeypatch.setattr(Database, 'initialize', count_initialize)
    real_check = Database.check_startup

    def check(self, *, integrity):
        assert integrity
        events.append('integrity')
        real_check(self, integrity=integrity)

    monkeypatch.setattr(Database, 'check_startup', check)

    class Listener:
        def handle_request(self):
            assert events == ['initialize']
            marker.unlink()
            assert control.command('resume') == 'ok'

        def service_actions(self):
            pass

        def serve_forever(self):
            events.append('serve')

        def server_close(self):
            pass

    runtime.run_server(
        8768, False, database_path=db.path, handler=None, server_factory=lambda *a: Listener(),
        initialize=app._initialize_runtime, activity_check=lambda: False,
        management_factory=app.collection_management, clear_state=app._clear_runtime_services,
        open_url=pytest.fail, control=control, nas_check=lambda _: db.validate_existing(),
        policy=RuntimeSettings('nas', False, False, False, False),
    )
    assert events == ['initialize', 'integrity', 'serve']
    assert len(list((tmp_path / 'backups').glob('pre-migration-*.sqlite3'))) == 1
