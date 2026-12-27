"""Manual read-only database checks on one database snapshot."""
from copy import deepcopy
import json
import os
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from stock_analysis.domains.financials import financial_storage
from stock_analysis.domains.indices import index_price_codec
from stock_analysis.domains.stocks import financing_storage
from stock_analysis.infrastructure.startup_state import file_identity
from stock_analysis.infrastructure.storage import (
    Database, StorageError, foreign_key_violations, sqlite_integrity, utc_now,
)
from stock_analysis.maintenance.runtime_activity import release_blocker


ITEMS = ('integrity', 'foreign_keys', 'financing', 'financial_json', 'index_prices')


class CheckBusy(RuntimeError):
    pass


class CheckInterrupted(Exception):
    pass


class DatabaseChecks:
    def __init__(self, db, gate, *, worker_active):
        self.db = Database(db.path, journal_mode=db.journal_mode, busy_timeout_ms=1500)
        self.gate = gate
        self.worker_active = worker_active
        self.report = db.path.parent / 'verification' / 'reports' / (db.path.name + '.checks.json')
        self.lock = Lock()
        self.stop = Event()
        self.worker = None
        self.task = None
        self.identity = None
        try:
            saved = json.loads(self.report.read_text(encoding='utf-8'))
            if saved['file'] == file_identity(self.db.path.stat()):
                self.identity = saved['file']
                self.task = saved['task']
                if self.task['status'] == 'running':
                    self._interrupt()
        except (OSError, ValueError, TypeError, KeyError):
            self.task = None

    def state(self):
        with self.lock:
            try:
                current = file_identity(self.db.path.stat())
            except (OSError, ValueError):
                current = None
            return {'task': deepcopy(self.task) if self.identity == current else None}

    def _save(self):
        self.report.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.report.with_suffix('.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump({'file': self.identity, 'task': self.task}, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.report)
        finally:
            temporary.unlink(missing_ok=True)

    def start(self, item):
        if not isinstance(item, str) or item not in (*ITEMS, 'all'):
            raise ValueError('请选择有效的数据库校验项目')
        with self.gate.lock:
            if self.gate.blocked or self.gate.active != 1 or (self.gate.stopping and self.gate.stopping()):
                raise CheckBusy('其他页面请求或后台任务正在处理，请稍后手动重试')
            # The caller already holds one admission. Keep a second until the
            # worker closes SQLite, so restore, compact and shutdown see it.
            self.gate.active += 1
        try:
            if self.worker_active() or release_blocker(self.db):
                raise CheckBusy('采集、分析或备份正在运行，请稍后手动重试')
            with self.lock:
                self.stop.clear()
                self.identity = file_identity(self.db.path.stat())
                task_id = uuid4().hex
                self.task = dict(id=task_id, selection=item, status='running', started_at=utc_now(),
                                 items={key: {'status': 'pending'} for key in (ITEMS if item == 'all' else (item,))})
                try:
                    self._save()
                except OSError:
                    self._interrupt()
                    raise
                self.worker = Thread(target=self._run, name='manual-database-check')
                try:
                    self.worker.start()
                except RuntimeError:
                    self._interrupt()
                    self._save()
                    raise
        except BaseException:
            self.gate.leave(background=True)
            raise
        return {'id': task_id}

    def cancel(self):
        self.stop.set()

    def close(self):
        self.cancel()
        if self.worker and self.worker.ident is not None:
            self.worker.join(timeout=10)
            if self.worker.is_alive():
                raise RuntimeError('数据库校验尚未关闭')

    def _check_cancelled(self):
        if self.stop.is_set():
            raise CheckInterrupted()

    def _check(self, conn, item, schema):
        if item == 'integrity':
            if sqlite_integrity(conn) != ['ok']:
                raise ValueError()
        elif item == 'foreign_keys':
            if foreign_key_violations(conn):
                raise ValueError()
        elif item == 'financing' and schema >= 4:
            financing_storage.check_retained_fields(conn, check_cancelled=self._check_cancelled)
        elif item == 'financial_json' and schema >= 35:
            financial_storage.check_financial_json(conn, check_cancelled=self._check_cancelled)
        elif item == 'index_prices' and schema >= 38:
            index_price_codec.check_storage(conn)
        else:
            raise StorageError('数据库版本不适用')

    def _interrupt(self):
        for row in self.task['items'].values():
            if row['status'] in ('pending', 'running'):
                row['status'] = 'skipped' if row['status'] == 'pending' else 'interrupted'
        self.task.update(status='interrupted', finished_at=utc_now())

    def _run(self):
        try:
            try:
                with self.db.connection() as conn:
                    conn.set_progress_handler(self.stop.is_set, 1000)
                    schema = conn.execute('PRAGMA user_version').fetchone()[0]
                    for item, row in self.task['items'].items():
                        self._check_cancelled()
                        with self.lock:
                            row.update(status='running', started_at=utc_now())
                        started = monotonic()
                        try:
                            self._check(conn, item, schema)
                            self._check_cancelled()
                            result = {'status': 'passed'}
                        except (ValueError, TypeError, OverflowError):
                            result = {'status': 'failed', 'error': '发现格式、内容或约束异常'}
                        except (CheckInterrupted, sqlite3.DatabaseError, StorageError):
                            with self.lock:
                                row.update(status='interrupted' if self.stop.is_set() else 'failed',
                                           error='检查中断' if self.stop.is_set() else 'SQLite 读取或校验失败')
                            raise
                        finally:
                            with self.lock:
                                row.update(elapsed_ms=round((monotonic() - started) * 1000), finished_at=utc_now())
                        with self.lock:
                            row.update(result)
            except (OSError, CheckInterrupted, sqlite3.DatabaseError, StorageError):
                with self.lock:
                    self._interrupt()
                    if not self.stop.is_set():
                        self.task.update(status='failed', error='无法继续读取当前数据库')
            else:
                with self.lock:
                    passed = all(row['status'] == 'passed' for row in self.task['items'].values())
                    self.task.update(status='passed' if passed else 'failed', finished_at=utc_now())
        finally:
            try:
                with self.lock:
                    if self.task['status'] == 'running':
                        self._interrupt()
                    try:
                        self._save()
                    except OSError:
                        self.task['report_error'] = '无法保存结果摘要'
            finally:
                self.gate.leave(background=True)
