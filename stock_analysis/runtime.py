"""Application server lifecycle, scheduler ownership and restore reloads."""
import json
import os
from contextlib import ExitStack

from stock_analysis.infrastructure.startup_state import consume_clean_shutdown, record_clean_shutdown
from stock_analysis.infrastructure.startup_timing import checkpoint, startup_timing

from stock_analysis.infrastructure.storage import Database, instance_lock
from stock_analysis.maintenance.database_restore import RestoreManager, RequestGate
from stock_analysis.collection.collection_management import Scheduler
from stock_analysis.collection.source_archive_service import SourceArchiveService
from stock_analysis.infrastructure.memory_reclaim import IdleMemoryReclaimer
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.runtime_settings import runtime_settings


def run_server(port, open_browser, *, database_path, handler, server_factory,
               initialize, activity_check, management_factory, clear_state, open_url, idle_cleanup=None,
               control=None, shutdown_activity=None, policy=None, nas_check=None,
               database_checks_factory=None):
    """Run one local listener and scheduler; drain both before restore/reload."""
    policy = policy or runtime_settings()
    if policy.isolated:
        nas_check(database_path)
    db = Database(database_path)
    manager = RestoreManager(db, activity_check=activity_check, preserve_source_state=policy.isolated)
    container = control if policy.isolated else None
    reloaded = False
    while True:
        if container and container.terminating:
            return
        with instance_lock(database_path):
            startup_reason = consume_clean_shutdown(db)
            if reloaded or manager.state.get('phase') == 'uncertain':
                startup_reason = '数据库恢复或恢复状态不确定'
            held = False
            prepared = None
            if policy.isolated:
                nas_check(database_path)
                db.validate_existing()
                held = container and container.release_held()
                if held:
                    if manager.state.get('phase') == 'uncertain':
                        raise RuntimeError('数据库恢复状态不确定')
                    with startup_timing(True, label='NAS发布准备'):
                        with process_lock(db.path, 'stock-workers'):
                            prepared = container.prepare_release(db)
                    if prepared is not None:
                        startup_reason = '发布准备已初始化数据库'
            server = server_factory(('0.0.0.0' if policy.isolated else '127.0.0.1', port), handler)
            server.nas_isolated = policy.isolated
            if container:
                server.database_path = db.path
            server.restore_manager = manager
            server.request_gate = RequestGate(stopping=(lambda: container.terminating) if container else None)
            server.scheduler = None
            server.expect_scheduler = policy.schedules
            server.memory_reclaimer = IdleMemoryReclaimer()
            with ExitStack() as cleanup:
                def close_reader():
                    if hasattr(server, 'index_reader'):
                        server.index_reader.close()
                cleanup.callback(_close_resource, control, close_reader)
                cleanup.callback(_close_resource, control, server.server_close)
                if container and held and not container.await_release(server):
                    return
                try:
                    opened = _serve_instance(server, db, reloaded, initialize, management_factory,
                                    idle_cleanup, cleanup, control, shutdown_activity or activity_check,
                                    open_browser, open_url, port, policy, startup_reason, prepared,
                                    database_checks_factory)
                except KeyboardInterrupt:
                    return
            if not manager.pending:
                if opened is not None:
                    with server.request_gate.lock:
                        idle = not server.request_gate.active
                        server.request_gate.blocked = True
                    if idle and not (shutdown_activity or activity_check)():
                        record_clean_shutdown(db, opened)
                return
            with process_lock(db.path, 'stock-workers'):
                result = manager.execute()
            summary = result['phase'] if policy.isolated else json.dumps(result, ensure_ascii=False)
            print('数据库恢复：' + summary, flush=True)
            clear_state()
            reloaded = True


def _serve_instance(server, db, reloaded, initialize, management_factory, idle_cleanup,
                    cleanup, control, activity_check, open_browser, open_url, port, policy,
                    startup_reason, prepared, database_checks_factory):
    """Keep cleanup registered before each resource's initialization can fail."""
    with startup_timing(policy.isolated or control is not None or os.environ.get('INVESTMENT_STARTUP_TIMING') == '1',
                        label='NAS启动' if policy.isolated else 'Windows启动'):
        checkpoint(f'保守启动（{startup_reason}）' if startup_reason else '正常启动（已确认上次正常退出）')
        with process_lock(db.path, 'stock-workers'):
            checkpoint('等待个股工作锁')
            initialize(db, skip_legacy=reloaded or not policy.legacy_import,
                       integrity=bool(startup_reason), prepared=prepared)
        opened = db.path.stat() if db.path.exists() else None
        if policy.isolated and control and control.terminating:
            return
        checkpoint('初始化收尾及释放工作锁')
        server.source_archive = SourceArchiveService(db, server.request_gate)
        management = management_factory(db)
        checkpoint('来源归档和采集管理服务创建')
        if policy.isolated and control:
            cleanup.callback(_close_resource, control, control.drain)
        if policy.schedules:
            _start_scheduler(server, management, idle_cleanup, cleanup, control)
        else:
            if idle_cleanup:
                _bind_idle_cleanup(server, idle_cleanup)
            management.recover()
            checkpoint('采集管理恢复')
            server.source_archive.recover()
            checkpoint('来源归档恢复')
            cleanup.callback(_close_resource, control, server.source_archive.close)
        if database_checks_factory:
            server.database_checks = database_checks_factory(db, server.request_gate)
            cleanup.callback(_close_resource, control, server.database_checks.close)
        print(f'NAS 隔离验证：{port}' if policy.isolated else f'季度分析页面：http://127.0.0.1:{port}/', flush=True)
        if control:
            control.bind(server, activity_check)
            cleanup.callback(lambda: control.detach(bool(server.restore_manager.pending)))
        if open_browser and not reloaded:
            open_url(f'http://127.0.0.1:{port}/')
    server.serve_forever()
    return opened


def _bind_idle_cleanup(server, cleanup):
    """Keep idle expiry running on NAS without enabling collection schedules."""
    original = getattr(server, 'service_actions', None)
    gate = server.request_gate
    deadline = gate.clock() + 30

    def poll():
        nonlocal deadline
        if original is not None:
            original()
        now = gate.clock()
        if now < deadline:
            return
        deadline = now + 30
        if gate.enter(background=True):
            try:
                cleanup(server)
            except Exception as exc:
                # A maintenance failure must not stop the HTTP listener.
                print(f'空闲缓存回收失败：{exc}', flush=True)
            finally:
                gate.leave(background=True)

    server.service_actions = poll


def _start_scheduler(server, management, idle_cleanup, cleanup, control):
    scheduler = Scheduler(management, gate=server.request_gate, archive=server.source_archive,
                          idle_cleanup=(lambda: idle_cleanup(server)) if idle_cleanup else None)
    def close_scheduler():
        thread = getattr(scheduler, 'thread', None)
        # Scheduler.start() recovers metadata before starting its thread.
        # If recovery fails, close() would join an unstarted thread and mask it.
        if thread is None or thread.ident is not None:
            scheduler.close()
    cleanup.callback(_close_resource, control, close_scheduler)
    server.scheduler = scheduler
    scheduler.start()


def _close_resource(control, close):
    try:
        close()
    except BaseException as exc:
        if control:
            with control.lock:
                control.cleanup_error = str(exc)
        raise
