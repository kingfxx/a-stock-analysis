"""Parent-side ownership of short-lived stock collection processes."""

import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock
from time import monotonic

from stock_analysis.infrastructure.process_coordination import child_lifetime
from stock_analysis.paths import PROJECT_ROOT


class StockCollectionProcesses:
    def __init__(self):
        self._lock = Lock()
        self._active = set()

    def active(self):
        with self._lock:
            return bool(self._active)

    def run(self, service, ref):
        with self._lock:
            if ref in self._active:
                return
            self._active.add(ref)
        try:
            with service.db.connection() as conn:
                operation = conn.execute("SELECT trigger_type FROM collection_operations WHERE operation_id=? "
                                         "AND task_key='stocks' AND status='running' AND worker_started_at IS NULL",
                                         (ref,)).fetchone()
            if operation is None:
                return
            started = monotonic()
            error = self._execute(service, ref, operation['trigger_type'])
            service.finish_interrupted(ref, error or '个股采集子进程退出前未完成任务')
            with service.db.connection() as conn:
                status = conn.execute('SELECT status FROM collection_operations WHERE operation_id=?', (ref,)).fetchone()[0]
            print(f'个股采集任务结束：{ref} {status} {monotonic()-started:.2f}s', flush=True)
        finally:
            with self._lock:
                self._active.remove(ref)

    def _execute(self, service, ref, trigger):
        settings = service.data.settings
        config = {name: str(Path(getattr(settings, name)).resolve())
                  for name in ('ROOT', 'CACHE', 'VALUATION_CACHE', 'CHIP_CACHE')}
        config['DATABASE_PATH'] = str(service.db.path.resolve())
        payload = (json.dumps(dict(ref=ref, settings=config, journal_mode=service.db.journal_mode,
                                   busy_timeout_ms=service.db.busy_timeout_ms)) + '\n').encode('ascii')
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        try:
            with child_lifetime() as attach:
                child = subprocess.Popen([sys.executable, '-u', '-m', 'stock_analysis.domains.stocks.collection_worker'],
                    cwd=PROJECT_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    close_fds=True, creationflags=flags)
                try:
                    attach(child.pid)
                    print(f'个股采集子进程启动：{ref} {trigger} PID {child.pid}', flush=True)
                    child.stdin.write(payload)
                    child.stdin.flush()
                    exitcode = child.wait()
                    summary = child.stdout.read(1024).decode('ascii', errors='replace').strip()
                finally:
                    # Grant errors only occur before any authorized operation is running.
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    child.stdin.close()
                    child.stdout.close()
        except OSError as exc:
            print(f'个股采集子进程启动失败：{ref} {exc}', flush=True)
            return f'个股采集子进程启动失败：{exc}'
        print(f'个股采集子进程退出：{ref} PID {child.pid} exit={exitcode} {summary}', flush=True)
        return f'个股采集子进程异常退出（{exitcode}）' if exitcode else None
