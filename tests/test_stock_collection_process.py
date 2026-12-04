import os
from datetime import date, datetime, timedelta, timezone
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import pytest

from stock_analysis.domains.stocks import collection_process
from stock_analysis.domains.stocks import collection_schedules
from stock_analysis.collection.collection_management import CollectionManagement
from stock_analysis.domains.stocks.collection_operations import StockCollections
from stock_analysis.domains.stocks.data_service import StockDataService
from stock_analysis.infrastructure.app_settings import AppSettings
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.storage import Database, SyncKey


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / 'stocks.sqlite3')
    db.initialize()
    settings = AppSettings(ROOT=tmp_path, DATABASE_PATH=db.path, CACHE=tmp_path / 'finance',
                           VALUATION_CACHE=tmp_path / 'valuation', CHIP_CACHE=tmp_path / 'chips')
    return StockCollections(db, StockDataService(settings), collection_process.StockCollectionProcesses())


def reserve(service, *, trigger='manual', mode='incremental', datasets=None):
    with service.db.connection(write=True) as conn:
        return service.reserve(conn, dict(codes=['600000'], datasets=datasets or ['prices'], mode=mode),
                               trigger=trigger)


PRICE_FIXTURE = '''
def fetch(code, adjustment, start, end):
    from stock_analysis.collection.execution_context import current_execution
    from stock_analysis.collection.collection import Cancelled
    if case == 'cancel':
        Path(marker).touch()
        while not current_execution.get()['cancelled']():
            time.sleep(.02)
        raise Cancelled('test cancel')
    return [dict(date=end,open=10.,close=10.,high=10.,low=10.,volume=10.,
                 raw=[end,'10','10','10','10','10'])]
'''


def child_fixture(monkeypatch, case, marker=None):
    popen = subprocess.Popen
    script = '''
import os, sys, time
from pathlib import Path
from stock_analysis.domains.stocks.collection_worker import main
from stock_analysis.domains.stocks.collection_operations import StockCollections
from stock_analysis.domains.stocks.price_service import PriceService
from stock_analysis.infrastructure.storage import SyncKey
import requests
def forbidden(*args, **kwargs):
    raise AssertionError('Tests must not contact an external provider')
requests.sessions.Session.request = forbidden
case, marker = sys.argv[1:]
''' + PRICE_FIXTURE + '''
PriceService._fetch = staticmethod(fetch)
if case == 'crash':
    original = StockCollections.collect
    def collect(self, code, dataset, full, collector):
        if dataset == 'dividends':
            ident=self.db.ensure_instrument(code)
            self.db.start_sync(SyncKey(ident,'dividends','test'),parser_version='v1',methodology_version='v1')
            os._exit(7)
        return original(self, code, dataset, full, collector)
    StockCollections.collect = collect
raise SystemExit(main())
'''

    def launch(args, **kwargs):
        if args[-1] == 'stock_analysis.domains.stocks.collection_worker':
            args = [args[0], '-B', '-u', '-c', script, case, str(marker or '')]
        return popen(args, **kwargs)

    monkeypatch.setattr(collection_process.subprocess, 'Popen', launch)


@pytest.mark.parametrize('trigger', ['manual', 'scheduled'])
def test_same_price_facts_publish_through_a_real_child(service, monkeypatch, capsys, trigger):
    child_fixture(monkeypatch, 'complete')
    ref = reserve(service, trigger=trigger, mode='full')
    with process_lock(service.db.path, 'application-instance-test'):
        service.run(ref)
    assert service.detail(ref)['status'] == 'complete'
    assert not service.workers_active()
    with service.db.connection() as conn:
        assert conn.execute('SELECT trade_date,close FROM raw_daily_prices').fetchone()[:] == (date.today().isoformat(), 10.)
        assert conn.execute('SELECT trade_date,close FROM adjusted_daily_prices').fetchone()[:] == (date.today().isoformat(), 10.)
        assert [row[:] for row in conn.execute('SELECT operation_id,status FROM sync_runs')] == [(ref, 'success')] * 2
    log = capsys.readouterr().out
    assert '子进程启动' in log and '子进程退出' in log and 'exit=0' in log


def test_crash_after_commit_reconciles_an_unbound_sync_without_touching_other_runs(service, monkeypatch):
    child_fixture(monkeypatch, 'crash')
    identity = service.db.ensure_instrument('600001')
    foreign = service.db.start_sync(SyncKey(identity, 'test', 'test'), parser_version='v1', methodology_version='v1')
    ref = reserve(service, mode='full', datasets=['prices', 'dividends'])
    service.run(ref)
    result = service.detail(ref)
    assert result['status'] == 'failed' and '7' in result['error']
    assert {row['dataset']: row['status'] for row in result['items']} == {'prices': 'complete', 'dividends': 'failed'}
    with service.db.connection() as conn:
        assert conn.execute('SELECT status FROM sync_runs WHERE id=?', (foreign,)).fetchone()[0] == 'running'
        assert conn.execute("SELECT status FROM sync_runs WHERE operation_id=? AND dataset='dividends'", (ref,)).fetchone()[0] == 'failed'
        assert conn.execute('SELECT count(*) FROM raw_daily_prices').fetchone()[0] == 1
    resumed = reserve(service, mode='resume', datasets=['prices', 'dividends'])
    assert {row['dataset']: row['status'] for row in service.detail(resumed)['items']} == {'prices': 'reused', 'dividends': 'pending'}


def test_parent_cancel_is_observed_by_the_child(service, monkeypatch, tmp_path):
    marker = tmp_path / 'entered'
    child_fixture(monkeypatch, 'cancel', marker)
    ref = reserve(service, mode='full')
    worker = Thread(target=service.run, args=(ref,), daemon=True)
    worker.start()
    try:
        _wait_for_file(marker)
        assert service.workers_active()
    finally:
        service.cancel()
        worker.join(10)
    assert not worker.is_alive()
    assert service.detail(ref)['status'] == 'cancelled'
    assert not service.workers_active()


def test_normal_scheduler_closes_slot_and_recovery_respects_completed_child(service, monkeypatch):
    child_fixture(monkeypatch, 'complete')
    instrument = service.db.ensure_instrument('600000')
    with service.db.connection(write=True) as conn:
        group_id = conn.execute("INSERT INTO stock_groups(name,position) VALUES('test',0)").lastrowid
        conn.execute('INSERT INTO stock_group_members(group_id,instrument_id,position) VALUES(?,?,0)',
                     (group_id, instrument))
    collection_schedules.configure(service.db, dict(enabled=True,local_time='18:00',rule=dict(frequency='daily'),
        params=dict(group_id=group_id,datasets=['prices'])))
    with service.db.connection(write=True) as conn:
        conn.execute("UPDATE collection_schedules SET updated_at='2026-01-01T00:00:00+00:00' WHERE task_key='stocks'")
    now = datetime(2026, 1, 2, 19, tzinfo=timezone(timedelta(hours=8)))
    collection_schedules.tick(service, now, lambda: False)
    with service.db.connection(write=True) as conn:
        assert conn.execute('SELECT status FROM collection_schedule_slots').fetchone()[0] == 'complete'
        conn.execute("UPDATE collection_schedule_slots SET status='running',finished_at=NULL")
    CollectionManagement(service.db, None, service).recover()
    with service.db.connection() as conn:
        assert conn.execute('SELECT status,attempts FROM collection_schedule_slots').fetchone()[:] == ('complete', 1)


def _wait_for_file(path):
    deadline = monotonic() + 10
    while not path.exists() and monotonic() < deadline:
        sleep(.02)
    assert path.exists()


@pytest.mark.skipif(os.name != 'nt', reason='Exercises Windows containment when the parent process is killed')
def test_parent_death_releases_the_worker_barrier(tmp_path):
    marker = tmp_path / 'child-ready'
    db = tmp_path / 'stocks.sqlite3'
    child_script = '''
from pathlib import Path
import sys,time
from stock_analysis.infrastructure.process_coordination import process_lock
assert sys.stdin.readline() == 'start\\n'
with process_lock(sys.argv[1], 'stock-workers', shared=True):
    Path(sys.argv[2]).touch()
    time.sleep(60)
'''
    parent_script = '''
import subprocess,sys,time
from stock_analysis.infrastructure.process_coordination import child_lifetime
with child_lifetime() as attach:
    child=subprocess.Popen([sys.executable,'-B','-c',sys.argv[1],sys.argv[2],sys.argv[3]],stdin=subprocess.PIPE)
    attach(child.pid)
    child.stdin.write(b'start\\n');child.stdin.flush()
    time.sleep(60)
'''
    parent = subprocess.Popen([sys.executable, '-B', '-c', parent_script, child_script, str(db), str(marker)],
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        _wait_for_file(marker)
        with pytest.raises(TimeoutError):
            with process_lock(db, 'stock-workers', timeout=.1):
                pytest.fail('Live worker did not hold its shared lock')
    finally:
        parent.kill()
        parent.wait(timeout=5)
    with process_lock(db, 'stock-workers', timeout=5):
        pass
