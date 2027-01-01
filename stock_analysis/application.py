"""Application assembly and shared service lifecycle. No HTTP Handler dependency."""
from __future__ import annotations

import sqlite3
import secrets
from functools import partial
from pathlib import Path
from stock_analysis.infrastructure.storage import Database, StorageError
from stock_analysis.domains.xueqiu.account import Account
from stock_analysis.infrastructure.startup_timing import checkpoint
from stock_analysis.domains.industries.industry_service import IndustryService
from stock_analysis.domains.indices.index_collection import recover_operations
from stock_analysis.maintenance.stock_cleanup import StockCleanupService
from stock_analysis.maintenance.maintenance import MaintenanceService
from stock_analysis.domains.research.assessment.analysis_service import AnalysisService
from stock_analysis.domains.research.assessment.checklist_snapshot import capture as checklist_capture
from stock_analysis.domains.research.assessment.checklist_validation import prompt as checklist_prompt, validate_for_publication as validate_checklist, OUTPUT_VERSION
from stock_analysis.domains.research.ai.ai_provider import ChatGPTProvider
from stock_analysis.domains.stocks.source_parsers import normalize_code
from stock_analysis.infrastructure.app_settings import AppSettings
from stock_analysis.infrastructure.runtime_settings import runtime_settings
from stock_analysis.domains.stocks.data_service import StockDataService
from stock_analysis.domains.stocks.collection_process import StockCollectionProcesses


settings = AppSettings()

data = StockDataService(settings)
_STOCK_PROCESSES = StockCollectionProcesses()

_SERVICE_LOCK = data._SERVICE_LOCK

_AI_SERVICES = {}
_SENTIMENT_SERVICES = {}

_INDUSTRY_SERVICES = {}

_MAINTENANCE_SERVICES = {}

_ALUMINUM_SERVICES = {}

_PORTFOLIO_SERVICES = {}

_LOCAL_REFERENCE_SERVICES = {}

LOCAL_SESSION_TOKEN = secrets.token_urlsafe(32)


def _local_references(key):
    """Assemble the shared reader and cache while the caller holds the service lock."""
    from stock_analysis.domains.valuation.local_reference import LocalReferenceCache, read_stock_reference

    if key not in _LOCAL_REFERENCE_SERVICES:
        reader = partial(read_stock_reference, cache=settings.CACHE, valuation_cache=settings.VALUATION_CACHE)
        _LOCAL_REFERENCE_SERVICES[key] = (reader, LocalReferenceCache())
    return _LOCAL_REFERENCE_SERVICES[key]


def portfolio_service():
    from stock_analysis.domains.portfolio.service import Portfolio

    with _SERVICE_LOCK:
        key = Path(settings.DATABASE_PATH).resolve()
        if key not in _PORTFOLIO_SERVICES:
            db = Database(key)
            reference, cache = _local_references(key)
            _PORTFOLIO_SERVICES[key] = Portfolio(db, db.path.parent / 'portfolio_sources', reference,
                                                 reference_cache=cache)
        return _PORTFOLIO_SERVICES[key]


def group_valuation_reader():
    from stock_analysis.domains.stocks.group_valuation import read_group_valuation

    with _SERVICE_LOCK:
        key = Path(settings.DATABASE_PATH).resolve()
        reader, cache = _local_references(key)
        return partial(read_group_valuation, Database(key), stock_reader=reader, cache=cache)


def aluminum_forecast():
    from stock_analysis.domains.research.sectors.aluminum.forecast import AluminumForecast
    with _SERVICE_LOCK:
        key = str(Path(settings.DATABASE_PATH).resolve())
        if key not in _ALUMINUM_SERVICES:
            _ALUMINUM_SERVICES[key] = AluminumForecast(Database(settings.DATABASE_PATH), LOCAL_SESSION_TOKEN)
        return _ALUMINUM_SERVICES[key]

def stock_collections():
    from stock_analysis.domains.stocks.collection_operations import StockCollections
    return StockCollections(Database(settings.DATABASE_PATH), data, _STOCK_PROCESSES)


xueqiu_account = Account()


def collection_management(db=None):
    from stock_analysis.collection.collection_management import CollectionManagement
    return CollectionManagement(db or Database(settings.DATABASE_PATH), industry_service(db), stock_collections(),
                                sentiment_tick=_tick_xueqiu_sentiment)


def _tick_xueqiu_sentiment():
    if not runtime_settings().models:
        from stock_analysis.domains.xueqiu.sentiment_storage import expire
        expire(Database(settings.DATABASE_PATH))
        return
    from stock_analysis.domains.xueqiu.sentiment import SentimentService
    shared = ai_service()
    with _SERVICE_LOCK:
        key = shared.db.path
        if key not in _SENTIMENT_SERVICES:
            _SENTIMENT_SERVICES[key] = SentimentService(shared.db, shared.provider)
        service = _SENTIMENT_SERVICES[key]
    service.tick()

def industry_service(initialized_db=None):
    with _SERVICE_LOCK:
        key = str(Path(settings.DATABASE_PATH).resolve())
        if initialized_db is not None and initialized_db.path != Path(key):
            raise ValueError('行业服务与运行数据库配置不符')
        if key not in _INDUSTRY_SERVICES:
            db = initialized_db
            if db is None:
                db = Database(key)
                db.initialize()
            _INDUSTRY_SERVICES[key] = IndustryService(db)
        return _INDUSTRY_SERVICES[key]

def ai_service():
    key = str(Path(settings.DATABASE_PATH).resolve())
    with _SERVICE_LOCK:
        if key not in _AI_SERVICES:
            db = Database(settings.DATABASE_PATH)
            if runtime_settings().isolated:
                from stock_analysis.domains.research.ai.nas_credentials import NAS_AI_ROOT, NasCredentials
                provider = ChatGPTProvider(NAS_AI_ROOT, credentials=NasCredentials(), retain_on_network_error=True)
            else:
                provider = ChatGPTProvider(db.path.parent / "ai-private")
            _AI_SERVICES[key] = AnalysisService(db, provider, snapshotter=checklist_capture, prompt_factory=checklist_prompt,
                                                validator=validate_checklist, output_version=OUTPUT_VERSION)
        return _AI_SERVICES[key]

def business_service():
    shared = ai_service()
    key = str(Path(settings.DATABASE_PATH).resolve()) + ':business'
    with _SERVICE_LOCK:
        if key not in _AI_SERVICES:
            from stock_analysis.domains.research.assessment import business_judgment as business
            _AI_SERVICES[key] = AnalysisService(shared.db, shared.provider, snapshotter=business.capture,
                prompt_factory=business.prompt, validator=business.validate, output_version=business.OUTPUT_VERSION, shared=shared)
        return _AI_SERVICES[key]

def analysis_history(*, business=False):
    from stock_analysis.domains.research.assessment.analysis_history import AnalysisHistory
    from stock_analysis.domains.research.assessment.business_judgment import OUTPUT_VERSION as BUSINESS_VERSION

    return AnalysisHistory(Database(settings.DATABASE_PATH), output_version=BUSINESS_VERSION if business else OUTPUT_VERSION,
                           include_company_reports=not business)


def _initialize_runtime(db, skip_legacy=False, *, integrity=True, prepared=None):
    runtime = db.initialize() if prepared is None else prepared
    StockCleanupService(db).recover()
    checkpoint('清理任务恢复')
    db.check_startup(integrity=integrity or runtime['migrated'])
    checkpoint('数据库检查收尾')
    from stock_analysis.domains.xueqiu.sentiment_storage import recover as recover_sentiment
    recover_sentiment(db)
    db.automatic_backup()
    checkpoint('自动备份检查及到期执行')
    from stock_analysis.domains.stocks.collection_operations import StockCollections
    StockCollections(db, data).recover_workers()
    checkpoint('个股采集恢复')
    recover_operations(db)
    checkpoint('指数采集恢复')
    recovered=db.recover_interrupted_runs()
    checkpoint('同步任务恢复')
    industry_recovered=IndustryService(db).recover_interrupted_runs()
    checkpoint('行业任务恢复')
    if runtime_settings().models:
        ai_recovered = ai_service().repository.recover()
    else:
        from stock_analysis.domains.research.assessment.analysis_repository import AnalysisRepository
        ai_recovered = AnalysisRepository(db, output_version=OUTPUT_VERSION).recover()
    checkpoint('分析任务恢复')
    chips,_=data.services(initialized=True)
    checkpoint('数据服务初始化')
    # After restoring, do not silently import newer external cache files into the snapshot.
    if not skip_legacy:
        for section in ('financing','shareholders'):
            for path in sorted((settings.CHIP_CACHE/section).glob('*.json')):
                try:chips.import_legacy(normalize_code(path.stem),section)
                except (ValueError,OSError,StorageError,sqlite3.DatabaseError) as exc:
                    print(f'{path.name} {section} 迁移未完成，原文件保留：{exc}',flush=True)
        for warning in data.import_p4_legacy(db):print(warning,flush=True)
    print(f"SQLite {runtime['sqlite_version']} / {runtime['journal_mode']} / "
          f"结构版本 {runtime['schema_version']}；恢复中断任务 {recovered} 个",flush=True)
    print(f'AI 中断任务 {ai_recovered} 个；雪球逐帖分类须独立启用',flush=True)
    print(f'行业中断任务 {industry_recovered} 个；行业仅通过独立入口更新',flush=True)

def _runtime_worker_activity():
    """Check in-memory workers without opening SQLite during exclusive maintenance."""
    if xueqiu_account.active() or _STOCK_PROCESSES.active():
        return True
    with _SERVICE_LOCK:
        for service in _INDUSTRY_SERVICES.values():
            with service._lock:
                if service._status['running']:
                    return True
        return (any(s.worker and s.worker.is_alive() for s in _AI_SERVICES.values())
                or any(s.active() for s in _SENTIMENT_SERVICES.values()))

def database_checks(db, gate):
    from stock_analysis.maintenance.database_checks import DatabaseChecks
    return DatabaseChecks(db, gate, worker_active=_runtime_worker_activity)


def _restore_activity():
    with Database(settings.DATABASE_PATH).connection() as conn:
        index_running=bool(conn.execute("SELECT 1 FROM collection_operations WHERE status='running'").fetchone())
    return index_running or _runtime_worker_activity()


def _shutdown_activity():
    from stock_analysis.maintenance.runtime_activity import has_background_work
    return _runtime_worker_activity() or has_background_work(Database(settings.DATABASE_PATH))


def _release_activity():
    from stock_analysis.maintenance.runtime_activity import release_blocker
    return release_blocker(Database(settings.DATABASE_PATH)) or ('worker' if _runtime_worker_activity() else '')


def _cancel_runtime_work():
    from stock_analysis.maintenance.runtime_activity import cancel_collections
    xueqiu_account.stop()
    cancel_collections(Database(settings.DATABASE_PATH))
    with _SERVICE_LOCK:
        service = _AI_SERVICES.get(str(Path(settings.DATABASE_PATH).resolve()))
        sentiment = _SENTIMENT_SERVICES.get(Path(settings.DATABASE_PATH).resolve())
    if sentiment:
        sentiment.stop()
    if service:
        # Both analysis variants share a queue. Cancel the waiting run first.
        with service.db.connection() as conn:
            active = [row[0] for row in conn.execute(
                "SELECT id FROM ai_analysis_runs WHERE status IN ('queued','running','validating') "
                "ORDER BY status='queued' DESC")]
        for run_id in active:
            service.cancel(run_id)

def _clear_runtime_services():
    global LOCAL_SESSION_TOKEN
    with _SERVICE_LOCK:
        if runtime_settings().isolated:
            LOCAL_SESSION_TOKEN = secrets.token_urlsafe(32)
        data.dashboard_cache.clear()
        data._SERVICES.clear(); _AI_SERVICES.clear(); _INDUSTRY_SERVICES.clear(); _MAINTENANCE_SERVICES.clear()
        _SENTIMENT_SERVICES.clear()
        data._DATA_LOCKS.clear()
        _ALUMINUM_SERVICES.clear()
        _PORTFOLIO_SERVICES.clear()
        _LOCAL_REFERENCE_SERVICES.clear()


def _expire_idle_caches(server):
    """Expire existing owners, then reclaim process heaps during verified idle time."""
    with _SERVICE_LOCK:
        owners = [data.dashboard_cache, *_INDUSTRY_SERVICES.values(), *_MAINTENANCE_SERVICES.values(), *_ALUMINUM_SERVICES.values(),
                  *_PORTFOLIO_SERVICES.values()]
        owners.extend(cache for _, cache in _LOCAL_REFERENCE_SERVICES.values())
        index_reader = getattr(server, 'index_reader', None)
        if index_reader is not None:
            owners.append(index_reader)
    removed = sum(owner.expire_idle() for owner in owners)
    if getattr(server, 'source_archive', None) is not None:
        _tick_xueqiu_sentiment()
    if removed:
        print(f'空闲缓存回收：{removed} 项（超过一小时未使用）', flush=True)
    reclaimer = getattr(server, 'memory_reclaimer', None)
    gate = getattr(server, 'request_gate', None)
    if reclaimer and gate and reclaimer.due(gate.last_request_at) and not _restore_activity():
        with gate.lock:
            if not gate.blocked and gate.active == 1 and reclaimer.due(gate.last_request_at):
                reclaimer.reclaim()
    return removed


def maintenance_service():
    with _SERVICE_LOCK:
        key = str(settings.DATABASE_PATH)
        if key not in _MAINTENANCE_SERVICES:
            _MAINTENANCE_SERVICES[key] = MaintenanceService(Database(settings.DATABASE_PATH))
        return _MAINTENANCE_SERVICES[key]
