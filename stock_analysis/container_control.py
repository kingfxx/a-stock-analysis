"""Container lifecycle on the same listener, admission gate and scheduler as desktop."""
import json
from os.path import samestat
from threading import Event
from time import monotonic, sleep

from stock_analysis.runtime_control import RuntimeControl


class ContainerControl(RuntimeControl):
    def __init__(self, check_mounts, cancel, *, release_held=lambda: False,
                 prepare_release=None, activity_counts=None):
        super().__init__()
        self.check_mounts = check_mounts
        self.cancel = cancel
        self.release_held = release_held
        self.prepare_release = prepare_release
        self.activity_counts = activity_counts
        self.admitted = Event()
        self.terminating = False
        self.last_poll = None
        self.failures = 0

    def await_release(self, server):
        """Keep HTTP in maintenance until admission, before recovery or scheduler startup."""
        server.request_gate.blocked = True
        server.timeout = .2
        with self.lock:
            self.phase = 'prepared'
        while not self.terminating and not self.admitted.is_set():
            server.handle_request()
        server.timeout = None
        with server.request_gate.lock:
            server.request_gate.blocked = False
        return not self.terminating

    def terminate(self, *_):
        # May interrupt startup, SQLite, or a lock holder. Never block here.
        self.terminating = True

    def bind(self, server, activity_check):
        self.last_poll = None
        self.bound_database = server.database_path.stat()
        original = server.service_actions
        cancelled = False
        recheck = False

        def poll():
            nonlocal cancelled, recheck
            original()
            self.last_poll = monotonic()
            if not self.terminating:
                return
            with self.lock:
                gate = server.request_gate
                with gate.lock:
                    active = gate.active
                    maintenance = gate.blocked and self.phase != 'frozen'
                if maintenance or server.restore_manager.pending:
                    return
                checks = getattr(server, 'database_checks', None)
                if checks is not None:
                    checks.cancel()
                if not cancelled or (recheck and not active):
                    if server.scheduler:
                        server.scheduler.stop_event.set()
                    if self.phase != 'frozen':
                        try:
                            self.cancel()
                        except Exception:
                            print('NAS 停机取消请求失败，等待现有工作退出', flush=True)
                    cancelled = True
                    # Already admitted requests may launch a worker before leaving.
                    recheck = bool(active)
                if not active:
                    with gate.lock:
                        gate.blocked = True
                    self.phase = 'stopping'

        server.service_actions = poll
        super().bind(server, activity_check)
        if self.release_held():
            with self.lock, server.request_gate.lock:
                server.request_gate.blocked = True
                self.phase = 'frozen'

    def drain(self):
        """Run under the instance lock after the scheduler and archive have closed."""
        if not self.terminating or self.activity_check is None:
            return
        deadline = monotonic() + 60
        while self.activity_check():
            if monotonic() >= deadline:
                raise RuntimeError('NAS 等待工作线程退出超时')
            sleep(.1)

    def _ready(self, *, frozen=False):
        server = self.server
        if self.terminating or self.phase != ('frozen' if frozen else 'running') or not server:
            return False
        if self.last_poll is None or monotonic() - self.last_poll > 5:
            return False
        with server.request_gate.lock:
            if (server.request_gate.blocked != frozen or server.restore_manager.pending
                    or server.restore_manager.state.get('phase') == 'uncertain'):
                return False
        scheduler = server.scheduler
        if server.expect_scheduler:
            if not scheduler or not scheduler.thread.is_alive() or scheduler.stop_event.is_set():
                return False
        elif scheduler is not None:
            return False
        self.check_mounts()
        return samestat(self.bound_database, server.database_path.stat())

    def command(self, action):
        """Only fixed status codes cross the container control socket."""
        with self.lock:
            result = self._command(action)
            if action == 'ready':
                self.failures = 0 if result == 'ok' else self.failures + 1
                if self.failures == 3:
                    print('NAS 连续三次未就绪，请检查挂载、维护和任务状态', flush=True)
            return result

    def _activity(self):
        try:
            if not self._ready():
                return 'unavailable'
            server = self.server
            with server.request_gate.lock:
                active = server.request_gate.active
            worker = server.source_archive.worker
            reason = self.activity_check() or ('archive' if worker and worker.is_alive()
                                                else 'request' if active else '')
            counts = self.activity_counts() if self.activity_counts else {}
            reason = reason or next((key for key, n in counts.items() if n), '')
            return json.dumps(dict(protocol=2, status='busy' if reason else 'idle',
                                   reason=reason, counts=counts))
        except Exception:
            return 'unavailable'

    def _command(self, action):
        if action == 'activity':
            return self._activity()
        if self.phase == 'prepared' and not self.terminating:
            if action == 'prepared':
                return 'ok'
            if action == 'resume':
                if self.release_held():
                    return 'release-held'
                self.phase = 'starting'
                self.admitted.set()
                return 'ok'
        if action == 'live':
            return 'ok' if self.phase not in ('failed', 'stopped') else 'unavailable'
        if action == 'resume':
            if self.terminating or self.phase != 'frozen':
                return 'not-frozen'
            if self.release_held():
                return 'release-held'
            with self.server.request_gate.lock:
                self.server.request_gate.blocked = False
            self.phase = 'running'
            return 'ok'
        if action == 'prepared':
            try:
                return 'ok' if self._ready(frozen=True) else 'unavailable'
            except Exception:
                return 'unavailable'
        if action not in ('ready', 'freeze'):
            return 'invalid'
        if action == 'freeze' and self.server:
            if self.server.restore_manager.pending:
                return 'restore'
            worker = self.server.source_archive.worker
            if worker and worker.is_alive():
                return 'archive'
            if self.phase == 'frozen':
                return 'already-frozen'
            if self.server.request_gate.blocked:
                return 'maintenance'
        try:
            if not self._ready():
                return 'unavailable'
            if action == 'freeze':
                if self._freeze_if_idle():
                    return 'request'
                self.phase = 'frozen'
            return 'ok'
        except ValueError as exc:
            reason = str(exc)
            return reason if reason in ('sync', 'collection', 'analysis', 'worker', 'backup') else 'unavailable'
        except Exception:
            return 'unavailable'
