"""Registered adapters over existing collectors; local reads never start source work."""
from __future__ import annotations

from calendar import monthrange
from datetime import datetime, timedelta
import json
import re
import sqlite3
from threading import Event, Thread

from stock_analysis.domains.indices import index_collection; from stock_analysis.domains.market import market_congestion; from stock_analysis.domains.research.sectors.shipping import shipping_collection
from stock_analysis.collection.collection import encoded
from stock_analysis.collection.collection_schedule import latest_daily_date, latest_financial_season_date
from stock_analysis.collection.collection_progress import attach_data_counts
from stock_analysis.infrastructure.storage import utc_now
from stock_analysis.infrastructure.startup_timing import checkpoint
from stock_analysis.collection import schedules as schedule_store, daily_process
from stock_analysis.domains.portfolio import history_collection
from stock_analysis.domains.etfs import collection as etf_collection

ZONE = market_congestion.ZONE
from stock_analysis.domains.xueqiu import operations as heat

TASKS = {
    'xueqiu_heat': dict(name='雪球热度',group='个股',providers=['xueqiu'],modes=['incremental','sentiment_backfill','review','check']),
    history_collection.TASK_KEY: dict(name='清仓股票未复权日线补采', group='持仓分析', providers=['tencent'],
        modes=['incremental'], manual_only=True, no_file=True, fixed_pacing=True),
    **{key:dict(spec,modes=['incremental','review'] + ([] if key=='trading_calendar' else ['run_day'])) for key,spec in daily_process.TASKS.items()},
    'stocks': dict(name='个股采集', group='个股', providers=['sina','eastmoney','tencent','baidu','cninfo','hkexnews','stockanalysis'], modes=['incremental','full','resume']),
    etf_collection.TASK_KEY: dict(name='ETF 采集', group='ETF', providers=['sina','eastmoney','tencent','sse_fund','szse_fund','cninfo'],
        modes=['incremental','full','resume'],datasets=etf_collection.DATASETS),
    'shipping_research_import': dict(name='航运既有研究资料导入', group='航运研究', providers=['user_excel'], modes=['incremental'], manual_only=True),
    'shipping_image_review': dict(name='航运月度图片核验导入', group='航运研究', providers=['mot'], modes=['incremental'], manual_only=True),
    'shipping_route_backfill': dict(name='航运财报航线明细回填', group='航运研究', providers=['company_reports'], modes=['incremental'], manual_only=True, no_file=True),
    'shipping_weekly': dict(name='航运 CCFI / SCFI 周度', group='航运研究', providers=['sse'], modes=['incremental','review']),
    'shipping_monthly': dict(name='航运官方月度指数与吞吐量', group='航运研究', providers=['mot'], modes=['incremental','backfill','review']),
    'market_financial': dict(name='全市场财务四表', group='全市场', providers=['eastmoney'],
                             action='financial_period', modes=['incremental', 'review', 'missing']),
    'trade_snapshot': dict(name='季度交易快照', group='全市场', providers=['eastmoney'],
                          action='cap_quarter', modes=['incremental', 'review']),
    'indices': dict(name='指数估值与行情', group='指数', providers=['csindex', 'legu', 'sws', 'sina'],
                    modes=['incremental', 'full', 'review', 'audit', 'backfill']),
    'market_congestion': dict(name='大盘拥挤度', group='市场指标', providers=['legu'],
                             modes=['incremental', 'review', 'full']),
    'sovereign_yields': dict(name='中美国债收益率', group='宏观', providers=['eastmoney'], modes=['incremental']),
}
# Project only summary fields inside SQLite: old result_json can contain megabytes
# of source manifests, per-company failures and statement field counts.
SUMMARY_FIELDS = ('message', 'network_requests', 'retries', 'scope_count', 'requested_count',
                  'returned_count', 'collection_progress', 'errors', 'channels', 'skipped', 'mode', 'remaining_count', 'missing_by_dataset')
RESULT_SUMMARY = 'json_object(' + ','.join("'" + key + "',json_extract(result_json,'$." + key + "')" for key in SUMMARY_FIELDS) + ", 'snapshot',json_object('skipped',json_extract(result_json,'$.snapshot.skipped')), 'work_progress',json_remove(json_extract(result_json,'$.work_progress'),'$.tasks'))"


def task(key):
    if not isinstance(key, str) or key not in TASKS:
        raise ValueError('未登记的采集任务')
    return TASKS[key]


def validate_params(key, params, *, scheduled=False):
    spec = task(key)
    if key == 'xueqiu_heat':
        return heat.validate(params,scheduled)
    if key == etf_collection.TASK_KEY:
        return etf_collection.validate_params(params,scheduled=scheduled)
    if key == 'stocks':
        from stock_analysis.domains.stocks.collection_operations import validate_params as validate_stock
        result = validate_stock(params)
        if scheduled and (result['mode'] != 'incremental' or 'group_id' not in result):
            raise ValueError('个股定时仅支持分组增量')
        return result
    if not isinstance(params, dict):
        raise ValueError('任务参数须为对象')
    allowed = {'mode'} if spec.get('no_file') else {'mode','file'} if spec.get('manual_only') else {'mode', 'target'} if 'action' in spec else {'mode', 'providers', 'start', 'end'} if key == 'indices' else {'mode','start','end'} if key == 'shipping_monthly' or key in daily_process.TASKS else {'mode'}
    if key=='trading_calendar':
        allowed = {'mode'}
    if key=='etf_shares':
        allowed = allowed | {'sz_codes'}
        if 'sz_codes' in params:
            codes = params['sz_codes']
            if (scheduled or not isinstance(codes,list) or not 1<=len(codes)<=100
                    or any(not isinstance(code,str) or not re.fullmatch(r'15[0-9]{4}',code) for code in codes)
                    or len(set(codes))!=len(codes) or 'start' not in params or 'end' not in params):
                raise ValueError('深市历史份额须手动指定起止日和 1 至 100 个不重复的深市 ETF 代码')
    if set(params) - allowed:
        raise ValueError('任务参数不在白名单中')
    params = dict(params)
    mode = params.setdefault('mode', 'incremental')
    if spec.get('manual_only'):
        if scheduled:raise ValueError('此任务仅支持手动运行')
        if not spec.get('no_file') and (not isinstance(params.get('file'),str) or not params['file'].strip() or len(params['file'])>1000):
            raise ValueError('请指定本地导入文件')
    if mode == 'run_day' and set(params) != {'mode'}:
        raise ValueError('仅运行日不能设置历史范围或指定代码')
    if mode not in spec['modes'] or scheduled and mode not in ('incremental','run_day'):
        raise ValueError('此任务不支持所选模式或定时方式')
    if 'action' in spec:
        from stock_analysis.domains.industries.industry_updates import validate_request
        validate_request(spec['action'], params.get('target'), mode == 'review')
    if key == 'shipping_monthly' or key in daily_process.TASKS:
        for boundary in ('start','end'):
            if boundary in params and (not isinstance(params[boundary],str) or index_collection.day(params[boundary]) != params[boundary]):
                raise ValueError('范围须为YYYY-MM-DD')
        if params.get('start','') > params.get('end','9999'):
            raise ValueError('日期范围倒置')
        if scheduled and set(params) & {'start','end'}:
            raise ValueError('自动检查不能配置历史范围')
    if key == 'indices':
        providers = params.setdefault('providers', spec['providers'])
        if not isinstance(providers, list) or not providers or any(p not in spec['providers'] for p in providers):
            raise ValueError('指数来源无效')
        for boundary in ('start', 'end'):
            if boundary in params:
                value = params[boundary]
                if not isinstance(value, str) or index_collection.day(value) != value:
                    raise ValueError('范围须为 YYYY-MM-DD')
        if params.get('start', '') > params.get('end', '9999'):
            raise ValueError('日期范围倒置')
        if scheduled and set(params) & {'start', 'end'}:
            raise ValueError('自动检查不能配置历史范围')
    return params


def validate_rule(rule):
    if not isinstance(rule, dict) or set(rule) - {'frequency', 'weekday', 'weekdays', 'daily_mode', 'day', 'window', 'days_before', 'days_after'}:
        raise ValueError('检查规则无效')
    rule = dict(rule)
    frequency = rule.get('frequency', 'daily')
    rule['frequency'] = frequency
    if frequency != 'daily' and 'daily_mode' in rule or frequency != 'weekly' and 'weekdays' in rule:
        raise ValueError('规则字段与频率不匹配')
    modes = ('calendar','weekdays','trading')
    if frequency == 'daily' and rule.get('daily_mode', 'calendar') not in modes:
        raise ValueError('每日模式无效')
    if frequency not in ('daily', 'weekly', 'monthly', 'financial_season'):
        raise ValueError('仅支持日、周、月、财报季规则')
    if frequency != 'weekly' and 'weekday' in rule or frequency != 'monthly' and ('day' in rule or 'window' in rule):
        raise ValueError('规则字段与频率不匹配')
    if frequency != 'financial_season' and set(rule) & {'days_before', 'days_after'}:
        raise ValueError('规则字段与频率不匹配')
    if frequency == 'financial_season':
        for field, default in (('days_before', 30), ('days_after', 7)):
            value = rule.setdefault(field, default)
            if type(value) is not int or not 0 <= value <= 90:
                raise ValueError('财报季提前／延后天数须为0—90')
    if frequency == 'weekly':
        if 'weekdays' in rule:
            values = rule['weekdays']
            if 'weekday' in rule or not isinstance(values, list) or not values or any(type(v) is not int or not 0 <= v <= 6 for v in values) or len(set(values)) != len(values):
                raise ValueError('请选择不重复的星期')
            rule['weekdays'] = sorted(values)
        else:
            value = rule.setdefault('weekday', 0)
            if type(value) is not int or not 0 <= value <= 6:
                raise ValueError('星期须为0—6（周一—周日）')
    if frequency == 'monthly':
        value = rule.setdefault('day', 1)
        if type(value) is not int or not 1 <= value <= 31:
            raise ValueError('月检查日须为1—31；短月按月末')
        if 'window' in rule:
            window = rule['window']
            if not isinstance(window, list) or len(window) != 2 or any(type(x) is not int for x in window) or not 1 <= window[0] <= window[1] <= 31:
                raise ValueError('发布窗口须为起止日[1—31,1—31]')
    return rule


def due_slot(schedule, now):
    """Latest due slot only: outages coalesce, never replay an unbounded backlog."""
    now = now.astimezone(ZONE)
    day = latest_daily_date(now, schedule['local_time'])
    rule = schedule['rule']
    frequency = rule['frequency']
    if frequency == 'financial_season':
        day = latest_financial_season_date(day, rule['days_before'], rule['days_after'])
    elif frequency == 'daily' and rule.get('daily_mode') == 'weekdays':
        day -= timedelta(days=max(0, day.weekday() - 4))
    elif frequency == 'weekly':
        selected = rule.get('weekdays', [rule.get('weekday', 0)])
        day -= timedelta(days=min((day.weekday() - value) % 7 for value in selected))
    elif frequency == 'monthly':
        if 'window' in rule:
            first, last = rule['window']
            if day.day < min(first, monthrange(day.year, day.month)[1]):
                day = day.replace(day=1) - timedelta(days=1)
            day = day.replace(day=min(day.day, last))
        else:
            target = min(rule['day'], monthrange(day.year, day.month)[1])
            if day.day < target:
                day = day.replace(day=1) - timedelta(days=1)
            day = day.replace(day=min(rule['day'], monthrange(day.year, day.month)[1]))
    return day.isoformat()


def next_check(schedule, now, conn=None):
    if not schedule['enabled']:
        return None
    if schedule['rule'].get('daily_mode')=='trading':
        local = now.astimezone(ZONE)
        start = local.date() + timedelta(days=int(local.strftime('%H:%M') >= schedule['local_time']))
        day = conn.execute('SELECT min(trade_date) FROM market_trading_calendar WHERE trade_date>=?',
                           (start.isoformat(),)).fetchone()[0]
        return datetime.fromisoformat(day+'T'+schedule['local_time']).replace(tzinfo=ZONE).isoformat() if day else None
    # Bounded local calendar search, including month-end and publication windows.
    for offset in range(370):
        day = now.astimezone(ZONE).date() + timedelta(days=offset)
        candidate = datetime.fromisoformat(day.isoformat() + 'T' + schedule['local_time']).replace(tzinfo=ZONE)
        if candidate > now and due_slot(schedule, candidate) == day.isoformat():
            return candidate.isoformat()
    return None


class CollectionManagement:
    def __init__(self, db, industry, stocks=None, *, sentiment_tick=None):
        self.db, self.industry = db, industry
        self.sentiment_tick = sentiment_tick
        if stocks is None:
            from stock_analysis.domains.stocks.collection_operations import StockCollections
            from stock_analysis.domains.stocks.data_service import StockDataService
            from stock_analysis.infrastructure.app_settings import AppSettings
            stocks = StockCollections(db, StockDataService(AppSettings(DATABASE_PATH=db.path,
                CACHE=db.path.parent/'fundamentals', VALUATION_CACHE=db.path.parent/'valuation', CHIP_CACHE=db.path.parent/'chips')))
        self.stocks = stocks

    def schedules(self, conn):
        result={}
        for key in TASKS:
            rules=schedule_store.read(conn,key)
            default=dict(enabled=False,local_time='07:00' if key=='xueqiu_heat' else '07:30' if key=='trading_calendar' else '18:00',timezone='Asia/Shanghai',updated_at=None,rule={'frequency':'daily'},params={'mode':'incremental'})
            result[key]=next((r for r in rules if r['schedule_id']==key),rules[0] if rules else default)
        return result

    def configure(self, key, command):
        spec=task(key)
        if isinstance(command, dict) and command.get('action') == 'toggle':
            from stock_analysis.collection.schedule_overview import toggle
            with self.db.connection(write=True) as conn:
                return toggle(conn, key, command)
        if key=='stocks':
            from stock_analysis.domains.stocks.collection_schedules import configure
            return configure(self.db,command)
        if isinstance(command,dict) and command.get('action')=='delete':
            if set(command)!={'action','schedule_key'}:
                raise ValueError('删除规则参数无效')
            with self.db.connection(write=True) as conn:
                schedule_store.delete(conn,key,command['schedule_key'])
            return dict(deleted=True)
        if not isinstance(command,dict) or set(command)-{'enabled','local_time','rule','params','schedule_key'}:
            raise ValueError('定时配置参数无效')
        with self.db.connection(write=True) as conn:
            rules=schedule_store.read(conn,key)
            selected=command.get('schedule_key',key)
            current=next((r for r in rules if r['schedule_id']==selected),None)
            current=dict(current or dict(enabled=False,local_time='07:00' if key=='xueqiu_heat' else '18:00',rule={'frequency':'daily'},params={'mode':'incremental'}))
            current.update(command)
            if spec.get('manual_only'):
                raise ValueError('此任务仅支持手动运行')
            if type(current['enabled']) is not bool or not isinstance(current['local_time'],str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',current['local_time']):
                raise ValueError('请指定布尔开关和北京时间HH:MM')
            current['rule']=validate_rule(current['rule'])
            if key=='xueqiu_heat' and (current['local_time']!='07:00' or current['rule']['frequency']!='daily'
                    or current['rule'].get('daily_mode','calendar')!='calendar'):
                raise ValueError('雪球仅支持每日北京时间07:00')
            if key=='trading_calendar' and (current['rule']['frequency']!='daily' or
                    current['rule'].get('daily_mode','calendar')!='calendar'):
                raise ValueError('交易日历更新须按日历日运行，不能依赖交易日历本身')
            if (key == etf_collection.TASK_KEY or key in daily_process.TASKS) and current['rule']['frequency']=='financial_season':
                raise ValueError('此任务自动检查仅支持日、周、月')
            if 'window' in current['rule'] and 'action' not in spec:
                raise ValueError('发布窗口仅适用于指定报告期／季度目标')
            if current['enabled'] or 'params' in command:
                current['params']=validate_params(key,current['params'],scheduled=True)
            if key=='market_congestion' and current['enabled'] and not market_congestion.initialized(conn):
                raise ValueError('请先完成拥挤度历史初始化')
            if 'schedule_key' not in command:
                current.pop('schedule_key',None)
            identity=schedule_store.save(conn,key,current)
        return dict(enabled=current['enabled'],rule=current['rule'],params=current['params'],local_time=current['local_time'],schedule_key=identity)

    def reserve(self, conn, key, params, *, scheduled=False, now=None):
        spec = task(key)
        if key=='xueqiu_heat':
            return heat.reserve(conn,params,now)
        if key in daily_process.TASKS:
            return daily_process.reserve(conn,key,params)
        if key == etf_collection.TASK_KEY:
            return etf_collection.reserve(conn,params,scheduled=scheduled,now=now)
        if key == 'stocks':
            return self.stocks.reserve(conn, params)
        if key == history_collection.TASK_KEY:
            return history_collection.reserve(conn, params)
        if key.startswith('shipping_'):
            return shipping_collection.reserve(conn,key,params)
        if 'action' in spec:
            if key == 'market_financial' and params['mode'] == 'missing':
                from stock_analysis.domains.market.market_financial_missing import require_initialised
                require_initialised(conn, params['target'])
            run = self.industry.reserve_refresh(conn, spec['action'], params['target'], params['mode'] == 'review')
            conn.execute('UPDATE collection_operations SET mode=? WHERE id=?', (params['mode'], run))
            return 'sw_update_runs:' + str(run)
        if key == 'market_congestion':
            operation = market_congestion.start(self.db, params['mode'], connection=conn)
        else:
            operation = index_collection.start_operation(self.db, params['mode'],
                params.get('providers', [] if key == 'sovereign_yields' else TASKS[key]['providers']),
                params.get('start'), params.get('end'),
                datasets=['bond_zh_us_rate'] if key == 'sovereign_yields' else None, connection=conn)
        return operation

    def execute(self, key, params, ref):
        try:
            if key == 'stocks':
                self.stocks.run(ref)
            elif key=='xueqiu_heat':
                if self.sentiment_tick and params.get('sentiment'):
                    daily_process.run(self.db,ref,worker='stock_analysis.domains.xueqiu.worker',
                                      on_wait=self._wake_xueqiu_sentiment)
                    self._wake_xueqiu_sentiment()
                else:
                    daily_process.run(self.db,ref,worker='stock_analysis.domains.xueqiu.worker')
            elif key in daily_process.TASKS:
                daily_process.run(self.db,ref)
            elif key == etf_collection.TASK_KEY:
                etf_collection.run(self.db,ref)
            elif key == history_collection.TASK_KEY:
                history_collection.run(self.db, ref)
            elif key.startswith('shipping_'):
                shipping_collection.run(self.db,ref)
            elif 'action' in task(key):
                options = {'missing_only': True} if key == 'market_financial' and params['mode'] == 'missing' else {}
                self.industry._refresh(TASKS[key]['action'], params['target'], params['mode'] == 'review', int(ref.split(':')[1]), **options)
            else:
                index_collection.run_operation(self.db, ref)
        except Exception as exc:
            with self.db.connection(write=True) as conn:
                if ref.startswith('sw_update_runs:'):
                    conn.execute("UPDATE collection_operations SET status='failed',finished_at=?,error=? WHERE id=? AND status='running'",
                                 (utc_now(), str(exc), int(ref.split(':')[1])))
                else:
                    conn.execute("UPDATE collection_operations SET status='failed',finished_at=?,error=? WHERE operation_id=? AND status='running'",
                                 (utc_now(), str(exc), ref))
                conn.execute("UPDATE collection_batches SET status='failed',finished_at=?,error=? WHERE operation_id=? AND status='running'",
                             (utc_now(), str(exc), ref))
            raise

    def _wake_xueqiu_sentiment(self):
        try:
            self.sentiment_tick()
        except Exception as exc:
            # A failed AI wakeup must never terminate a running collection subprocess.
            print(f'雪球逐帖分类启动失败（{type(exc).__name__}）',flush=True)

    def run_schedule_once(self, key, identity):
        task(key)
        with self.db.connection(write=True) as conn:
            rule = next((r for r in schedule_store.read(conn, key) if r['schedule_id'] == identity), None)
            if not rule:
                raise ValueError('计划不存在或已删除，请刷新计划概览')
            params = validate_params(key, rule['params'], scheduled=True)
            if key == 'stocks':
                params.setdefault('include_hk', False)
            if key == etf_collection.TASK_KEY:
                ref = etf_collection.reserve(conn, params, plan_only=True)
            else:
                ref = self.reserve(conn, key, params)
            conn.execute("UPDATE collection_operations SET scope_json=json_set(scope_json,'$.schedule_task',?) "
                         "WHERE operation_id=?", (identity, ref))
        if key == 'stocks':
            return self.stocks.dispatch(ref)
        return self._dispatch(key, params, ref)

    def start(self, key, params):
        if key == "xueqiu_heat" and params == {"mode": "sentiment_resume"}:
            from stock_analysis.domains.xueqiu.sentiment_storage import resume
            result = resume(self.db)
            if self.sentiment_tick:
                self.sentiment_tick()
            return result
        params = validate_params(key, params)
        if key == 'stocks':
            return self.stocks.start(params)
        with self.db.connection(write=True) as conn:
            ref = self.reserve(conn, key, params)
        return self._dispatch(key, params, ref)

    def _dispatch(self, key, params, ref):
        Thread(target=self.execute, args=(key, params, ref), daemon=True, name='collection-' + key).start()
        return dict(operation_ref=ref, status='running')

    def cancel(self, key):
        task(key)
        if key == 'stocks':
            return self.stocks.cancel()
        if 'action' in TASKS[key]:
            raise ValueError('此任务暂不提供用户停止；已提交分段保留，可在失败后按原范围重试')
        predicate, args = self._predicate(key)
        with self.db.connection(write=True) as conn:
            conn.execute('UPDATE collection_operations SET cancel_requested=1 WHERE status=\'running\' AND ' + predicate, args)
        return dict(cancel_requested=True)

    @staticmethod
    def _predicate(key):
        return 'task_key=?', (key,)

    def configure_rate(self, key, provider, settings):
        from stock_analysis.collection.collection_rate_limits import save
        with self.db.connection(write=True) as conn:
            return save(conn, key, provider, settings)

    def read(self, *, compact=True):
        from stock_analysis.collection.collection_rate_limits import describe
        now = datetime.now(ZONE)
        items = []
        with self.db.connection() as conn:
            schedules = self.schedules(conn)
            for key, spec in TASKS.items():
                if key == 'stocks':
                    if self.stocks:
                        from stock_analysis.domains.stocks.collection_schedules import task_summary
                        items.append(task_summary(self.stocks, conn))
                    continue
                if 'action' in spec:
                    rows = [dict(r) for r in conn.execute('SELECT id,action,target,recheck,mode,started_at,finished_at,status,error,' + RESULT_SUMMARY + ' AS result_json FROM collection_operations WHERE action=? ORDER BY id DESC LIMIT 20', (spec['action'],))]
                    for row in rows:
                        row['operation_ref'] = 'sw_update_runs:' + str(row['id'])
                else:
                    predicate, args = self._predicate(key)
                    rows = [dict(r) for r in conn.execute('SELECT operation_id,mode,scope_json,status,started_at,finished_at,cancel_requested,error,' + RESULT_SUMMARY + ' AS result_json FROM collection_operations WHERE ' + predicate + ' ORDER BY started_at DESC LIMIT 20', args)]
                    for row in rows:
                        row['operation_ref'] = row['operation_id']
                for row in rows:
                    row['result'] = json.loads(row.pop('result_json') or '{}')
                    if 'scope_json' in row:
                        row['scope'] = json.loads(row.pop('scope_json'))
                attach_data_counts(conn, rows, spec['providers'])
                latest = rows[0] if rows else None
                batches = [dict(r) for r in conn.execute('SELECT id,dataset,source_system,status,coverage_status,scope_start,scope_end,started_at,finished_at,error '
                    'FROM collection_batches WHERE operation_id=? ORDER BY id DESC LIMIT 100', (latest['operation_ref'],))] if latest else []
                source = conn.execute('SELECT s.obtained_at FROM collection_sources s WHERE s.batch_id IN '
                    '(SELECT id FROM collection_batches WHERE operation_id=?) ORDER BY s.obtained_at DESC LIMIT 1', (latest['operation_ref'],)).fetchone() if latest else None
                cooling = [dict(r) for r in conn.execute('SELECT source_system,cooldown_until,reason FROM collection_provider_state WHERE source_system IN (' + ','.join('?' for _ in spec['providers']) + ')', spec['providers'])]
                slots = [dict(r) for r in conn.execute('SELECT * FROM collection_schedule_slots WHERE schedule_id IN (SELECT schedule_id FROM collection_schedules WHERE task_key=?) ORDER BY slot_key DESC LIMIT 10', (key,))]
                schedule = dict(schedules[key])
                rules=schedule_store.read(conn,key)
                schedule['enabled']=any(r['enabled'] for r in rules)
                schedule['next_check']=min((value for r in rules if (value:=next_check(r,now,conn))),default=None)
                coverage_states={r[0] for r in conn.execute('SELECT DISTINCT coverage_status FROM collection_batches WHERE operation_id=?',
                    (latest['operation_ref'],))} if latest else set()
                coverage=('complete' if coverage_states=={'complete'} else 'empty' if coverage_states=={'empty'}
                    else 'partial' if 'partial' in coverage_states else 'unknown')
                if key == etf_collection.TASK_KEY and coverage_states == {'empty','complete'}:
                    coverage = 'complete'
                items.append(dict(task_key=key,rules=[dict(r,next_check=next_check(r,now,conn)) for r in schedule_store.read(conn,key)], **spec, supports_cancel='action' not in spec,
                    rate_limits=[] if spec.get('manual_only') or spec.get('fixed_pacing') else describe(conn,key,spec['providers']),
                    schedule=schedule, running=bool(conn.execute("SELECT 1 FROM collection_operations WHERE task_key=? AND status='running' LIMIT 1",(key,)).fetchone()),
                    last_check=source[0] if source else None,
                    last_success=next((r['finished_at'] for r in rows if r['status'] == 'complete'), None),
                    history=rows, batches=batches, cooldowns=cooling, slots=slots,
                    coverage=coverage, **(heat.options(conn) if key=="xueqiu_heat" else {})))
            from stock_analysis.collection.schedule_overview import attach_history
            attach_history(conn, items, RESULT_SUMMARY)
            from stock_analysis.domains.xueqiu.sentiment_read import attach_run_progress
            for item in items:
                if item['task_key'] == 'xueqiu_heat':
                    runs = item['history'] + [run for rule in item['rules'] for run in rule.get('history',[])]
                    attach_run_progress(conn,runs)
                    item['last_success'] = next((r.get('display_finished_at',r['finished_at']) for r in item['history']
                        if r.get('display_status',r['status']) == 'complete'), None)
        if not compact:
            for item in items:
                item.setdefault('coverage_note','仅最近运行的分段诊断；全历史及逐字段覆盖未知')
            return dict(tasks=items,generated_at=utc_now())
        # Presets repeat across providers on every poll. Send each distinct template once.
        presets = []
        for item in items:
            if item.get('schedule',{}).get('updated_at') is None:
                item.get('schedule',{}).pop('updated_at',None)
            for rate in item.get('rate_limits',[]):
                if rate.get('updated_at') is None:
                    rate.pop('updated_at',None)
                for field in ('default','faster'):
                    preset = rate.get(field)
                    if preset is not None:
                        if preset not in presets:
                            presets.append(preset)
                        rate[field] = presets.index(preset)
        return dict(tasks=items, rate_presets=presets, generated_at=utc_now())

    def detail(self, key, ref, before_batch_id=None):
        spec = task(key)
        from stock_analysis.collection.evidence import operation_segments
        if key == 'stocks':
            row=self.stocks.detail(ref)
            row['batch_page']=operation_segments(self.db,key,ref,before_batch_id)
            return row
        if not isinstance(ref, str) or len(ref) > 100:
            raise ValueError('运行引用无效')
        with self.db.connection() as conn:
            if 'action' in spec:
                if not ref.startswith('sw_update_runs:') or not ref.split(':')[1].isdigit():
                    raise ValueError('行业运行引用无效')
                row = conn.execute('SELECT * FROM collection_operations WHERE id=? AND action=?', (int(ref.split(':')[1]), spec['action'])).fetchone()
            else:
                predicate, args = self._predicate(key)
                row = conn.execute('SELECT * FROM collection_operations WHERE operation_id=? AND ' + predicate, (ref, *args)).fetchone()
            if row is None:
                raise ValueError('任务运行不存在')
            row = dict(row)
            row['result'] = json.loads(row.pop('result_json'))
            if 'scope_json' in row:
                row['scope'] = json.loads(row.pop('scope_json'))
            if key == 'xueqiu_heat':
                from stock_analysis.domains.xueqiu.sentiment_read import attach_run_progress
                attach_run_progress(conn,[row])
        row['batch_page']=operation_segments(self.db,key,ref,before_batch_id)
        return row

    def recover(self):
        # Called only under the server instance lock after domain recovery.
        if self.stocks:
            self.stocks.recover()
        with self.db.connection(write=True) as conn:
            recovered_at = utc_now()
            conn.execute("""UPDATE collection_batches SET status='failed',finished_at=?,error='日频任务中断'
                WHERE status='running' AND operation_id LIKE 'daily:%'""",(recovered_at,))
            conn.execute("""UPDATE collection_operations SET status='failed',finished_at=?,error='日频任务中断'
                WHERE status='running' AND operation_id LIKE 'daily:%'""",(recovered_at,))
            # These manual refresh batches have no parent operation to recover them.
            conn.execute(
                "UPDATE collection_batches SET status='failed', finished_at=?, "
                "error='后台重启，已归档来源保留' WHERE domain='research_aluminum' AND status='running'",
                (recovered_at,),
            )
            conn.execute("UPDATE collection_schedule_slots SET status='complete',finished_at=(SELECT finished_at "
                         "FROM collection_operations WHERE operation_id=operation_ref),updated_at=?,error=NULL "
                         "WHERE status='running' AND EXISTS (SELECT 1 FROM collection_operations "
                         "WHERE operation_id=operation_ref AND task_key='stocks' AND status='complete')", (recovered_at,))
            conn.execute("UPDATE collection_schedule_slots SET status=CASE WHEN attempts<2 THEN 'pending' ELSE 'failed' END,"
                         "updated_at=?,error='后台中断；已提交分段保留，最多自动恢复一次' WHERE status='running'", (recovered_at,))
            conn.execute("UPDATE collection_batches SET status='skipped',finished_at=?,error='后台中断，本轮未请求' "
                         "WHERE status='pending' AND operation_id IN (SELECT operation_id FROM collection_operations "
                         "WHERE task_key=? AND status<>'running')", (recovered_at, history_collection.TASK_KEY))

    @staticmethod
    def target_complete(conn, key, params):
        """Only explicit, validated complete coverage stops a publication window."""
        spec = TASKS[key]
        if 'action' not in spec:
            return False
        run = conn.execute("SELECT id,result_json FROM collection_operations WHERE action=? AND target=? AND status='complete' ORDER BY id DESC LIMIT 1",
                           (spec['action'], params['target'])).fetchone()
        if not run or json.loads(run['result_json'] or '{}').get('failures'):
            return False
        rows = conn.execute('SELECT dataset,status,coverage_status FROM collection_batches WHERE operation_id=?',
                            ('sw_update_runs:' + str(run['id']),)).fetchall()
        prefix = 'market.financial.' if key == 'market_financial' else 'market.trade_snapshot'
        rows = [r for r in rows if r['dataset'].startswith(prefix)]
        required = 4 if key == 'market_financial' else 1
        return len(rows) >= required and all(r['status'] == 'complete' and r['coverage_status'] == 'complete' for r in rows)

    def tick(self, *, now=None, stopped=lambda:False):
        now = now or datetime.now(ZONE)
        if self.stocks:
            from stock_analysis.domains.stocks.collection_schedules import tick
            tick(self.stocks, now, stopped)
        with self.db.connection() as conn:
            all_rules=[r for key in TASKS if key!='stocks' for r in schedule_store.read(conn,key)]
        for schedule in all_rules:
            key= schedule['task_key']
            schedule_id= schedule['schedule_id']
            if key == 'stocks':
                continue
            if stopped():
                return
            # Congestion daily checks retain initialization, manual reuse,
            # metadata_only and cooldown semantics. There is only one scheduler.
            if not schedule['enabled']:
                continue
            params = validate_params(key, schedule['params'], scheduled=True)
            slot = due_slot(schedule, now)
            scheduled_at = datetime.fromisoformat(slot + 'T' + schedule['local_time']).replace(tzinfo=ZONE)
            if schedule['updated_at'] and scheduled_at < datetime.fromisoformat(schedule['updated_at']):
                continue  # Saving/enabling starts with the next future slot, never an old backlog.
            with self.db.connection(write=True) as conn:
                if not schedule_store.allows_slot(conn,schedule,slot,now):
                    continue
                # Recheck under the same transaction as domain reservation.
                current = next((r for r in schedule_store.read(conn,key) if r['schedule_id']==schedule_id),None)
                if stopped() or not current or not current['enabled'] or current != schedule:
                    continue
                if 'window' in schedule['rule'] and self.target_complete(conn, key, params):
                    continue
                old = conn.execute('SELECT * FROM collection_schedule_slots WHERE schedule_id=? AND slot_key=?', (schedule_id, slot)).fetchone()
                if old and old['status'] != 'pending':
                    continue
                # Do not start during any relevant source cooldown. No slot is consumed.
                is_etf = key == etf_collection.TASK_KEY
                providers = [etf_collection.SCHEDULED_PROVIDERS[item] for item in params['datasets']] if is_etf else TASKS[key]['providers']
                states = conn.execute('SELECT cooldown_until FROM collection_provider_state WHERE source_system IN (' + ','.join('?' for _ in providers) + ')', providers).fetchall()
                blocked = sum(bool(r[0] and datetime.fromisoformat(r[0]) > now) for r in states)
                cooling = blocked == len(providers) if is_etf or key in daily_process.TASKS else bool(blocked)
                skip_reason=None
                if key=='market_congestion':
                    if not market_congestion.initialized(conn):
                        continue
                    if cooling:
                        skip_reason='本次到期检查因来源冷却跳过'
                    elif schedule['rule']=={'frequency':'daily'} and conn.execute(
                        "SELECT 1 FROM collection_sources s JOIN collection_batches b ON b.id=s.batch_id WHERE s.dataset=? "
                        "AND s.parse_status='complete' AND b.status='complete' AND b.trigger_type IN ('manual','scheduled','index_dependency') "
                        "AND datetime(s.obtained_at)>=datetime(?) AND datetime(s.obtained_at)<=datetime(?) LIMIT 1",
                        (market_congestion.DATASETS['html_recent_table'],scheduled_at.isoformat(),now.isoformat())).fetchone():
                        skip_reason='本次到期时段已完成HTML检查，复用检查结果'
                if cooling and key!='market_congestion':
                    continue
                try:
                    if params['mode'] == 'run_day':
                        ref = self.reserve(conn, key, dict(params, scheduled_at=scheduled_at.isoformat()))
                    elif key in (etf_collection.TASK_KEY,'xueqiu_heat'):
                        ref = self.reserve(conn,key,params,scheduled=True,now=now)
                    else:
                        ref = self.reserve(conn, key, params)
                except ValueError:
                    continue  # Busy or uninitialized; retry when admissible.
                conn.execute("UPDATE collection_operations SET trigger_type='scheduled' WHERE operation_id=?",(ref,))
                if 'action' not in TASKS[key]:
                    conn.execute("UPDATE collection_operations SET scope_json=json_set(scope_json,'$.trigger','scheduled','$.schedule_task',?,'$.schedule_slot',?) WHERE operation_id=?",
                                 (schedule_id, slot, ref))
                stamp = utc_now()
                conn.execute("UPDATE collection_schedule_slots SET status='failed',updated_at=?,error='漏跑已合并到最新槽位' "
                             "WHERE schedule_id=? AND status='pending' AND slot_key<>?", (stamp, schedule_id, slot))
                conn.execute("INSERT INTO collection_schedule_slots VALUES(?,?,'running',?,1,?,NULL,?,NULL) ON CONFLICT(schedule_id,slot_key) DO UPDATE SET "
                             "status='running',operation_ref=excluded.operation_ref,attempts=attempts+1,started_at=excluded.started_at,finished_at=NULL,updated_at=excluded.updated_at,error=NULL",
                             (schedule_id, slot, ref, stamp, stamp))
                if skip_reason:
                    conn.execute("UPDATE collection_operations SET status='complete',finished_at=?,result_json=? WHERE operation_id=?",
                        (stamp,encoded(dict(message=skip_reason,skipped=True,network_requests=0)),ref))
                    conn.execute("UPDATE collection_schedule_slots SET status='complete',finished_at=? WHERE schedule_id=? AND slot_key=?",(stamp,schedule_id,slot))
                    continue
            error = None
            try:
                self.execute(key, params, ref)
            except Exception as exc:
                error = str(exc)
            with self.db.connection(write=True) as conn:
                if 'action' in TASKS[key]:
                    result = conn.execute('SELECT status,error FROM collection_operations WHERE id=?', (int(ref.split(':')[1]),)).fetchone()
                else:
                    result = conn.execute('SELECT status,error FROM collection_operations WHERE operation_id=?', (ref,)).fetchone()
                status = 'complete' if result and result['status'] == 'complete' and error is None else 'failed'
                if status == 'failed' and stopped():
                    attempts = conn.execute('SELECT attempts FROM collection_schedule_slots WHERE schedule_id=? AND slot_key=?', (schedule_id, slot)).fetchone()[0]
                    if attempts < 2:
                        status = 'pending'
                conn.execute('UPDATE collection_schedule_slots SET status=?,finished_at=?,updated_at=?,error=? WHERE schedule_id=? AND slot_key=?',
                             (status, utc_now(), utc_now(), error or (result['error'] if result else '领域任务无结果'), schedule_id, slot))


class Scheduler:
    def __init__(self, management, *, gate=None, archive=None, idle_cleanup=None):
        self.management, self.gate = management, gate
        self.archive = archive
        self.idle_cleanup = idle_cleanup
        self.stop_event = Event()
        self.thread = Thread(target=self._loop, daemon=True, name='collection-scheduler')

    def start(self):
        self.management.recover()
        checkpoint('采集管理恢复')
        if self.archive:
            self.archive.recover()
            checkpoint('来源归档恢复')
        self.thread.start()
        checkpoint('调度线程启动')

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                admitted = self.gate is None or self.gate.enter(background=True)
                if admitted:
                    try:
                        if not self.stop_event.is_set():
                            if self.idle_cleanup:
                                self.idle_cleanup()
                            if self.archive:
                                try:
                                    self.archive.tick()
                                except (ValueError, OSError, sqlite3.DatabaseError) as exc:
                                    print('响应归档检查：' + str(exc), flush=True)
                            self.management.tick(stopped=self.stop_event.is_set)
                    finally:
                        if self.gate:
                            self.gate.leave(background=True)
            except (ValueError, OSError, sqlite3.DatabaseError) as exc:
                print('统一采集检查：' + str(exc), flush=True)
            self.stop_event.wait(30)

    def close(self):
        self.stop_event.set()
        if self.management.stocks:
            self.management.stocks.cancel()
        with self.management.db.connection(write=True) as conn:
            conn.execute("UPDATE collection_operations SET cancel_requested=1 WHERE status='running' AND (operation_id IN "
                         "(SELECT operation_ref FROM collection_schedule_slots WHERE status='running') OR trigger_type='scheduled' OR operation_id LIKE 'daily:%')")
        self.thread.join(timeout=90)
        if self.thread.is_alive():
            raise RuntimeError('统一采集尚未停止，不能关闭数据库')
        if self.archive:
            self.archive.close()
        if self.management.stocks:
            import time
            deadline = time.monotonic() + 60
            while True:
                with self.management.db.connection() as conn:
                    active = conn.execute("SELECT 1 FROM collection_operations WHERE (task_key='stocks' OR operation_id LIKE 'daily:%') AND status='running' LIMIT 1").fetchone()
                if not active and not self.management.stocks.workers_active():
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError('个股采集尚未退出，不能关闭数据库')
                time.sleep(.1)
