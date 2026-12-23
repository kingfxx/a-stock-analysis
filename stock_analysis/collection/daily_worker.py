"""Child entry point for registered daily operations. Never imports AKShare."""
from datetime import datetime, timedelta
import json
import os
import re
import sys
from threading import Thread
from zoneinfo import ZoneInfo

from stock_analysis.collection.collection import Cancelled, ProviderBlocked, RequestCollector, encoded
from stock_analysis.collection.daily_process import TASKS
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.runtime_settings import require_collection
from stock_analysis.infrastructure.storage import Database, utc_now


def work(conn,key,scope,now):
    today = now.date().isoformat()
    if key=='trading_calendar':
        return today,[(today,'calendar')]
    def cutoff(at):
        lag = key=='etf_shares' or (key=='daily_snapshot' and at.hour<16)
        return (at.date()-timedelta(days=int(lag))).isoformat()

    single = scope['mode']=='run_day'
    anchor = datetime.fromisoformat(scope['scheduled_at']) if single and scope.get('scheduled_at') else now
    boundary = cutoff(anchor)
    first,last = conn.execute('SELECT min(trade_date),max(trade_date) FROM market_trading_calendar').fetchone()
    required = scope.get('end',boundary)
    if not last or (required>last and required[:4]!=last[:4]):
        raise ValueError('请先通过指数采集更新交易日历')
    latest = conn.execute('SELECT max(trade_date) FROM market_trading_calendar WHERE trade_date<=?',(boundary,)).fetchone()[0]
    end = scope.get('end',latest)
    if not latest or end>latest or scope.get('start',end)<first or scope.get('start',end)>end:
        raise ValueError(f'范围须在交易日历内，最晚 {latest}')
    # Keep the real latest day for exchange feeds that cannot serve old lists.
    if single and key in ('etf_pcf','etf_shares') and cutoff(now)>boundary:
        latest = conn.execute('SELECT max(trade_date) FROM market_trading_calendar WHERE trade_date<=?',
                              (cutoff(now),)).fetchone()[0]
    if single and key=='daily_snapshot':
        from stock_analysis.domains.market.market_trade_snapshot import has_snapshot
        return end, [] if has_snapshot(conn,end) else [(end,'market')]
    review = scope['mode']=='review'
    items = {'etf_pcf':scope.get('codes'), 'etf_shares':scope.get('sz_codes') or ['sh','sz'],
             'daily_snapshot':['market']}[key]
    tasks = []
    for item in items:
        if key=='etf_pcf':
            sql = 'SELECT DISTINCT trade_date FROM etf_pcf_snapshots WHERE code=? AND definition_version="pcf-v1"'
            args = (item,)
        elif key=='etf_shares' and scope.get('sz_codes'):
            sql = "SELECT DISTINCT trade_date FROM etf_daily_shares WHERE exchange='sz' AND code=?"
            args = (item,)
        elif key=='etf_shares':
            sql = 'SELECT DISTINCT trade_date FROM etf_daily_shares WHERE source=?'
            args = (item+'_list',)
        else:
            sql = """SELECT scope_start FROM collection_batches WHERE dataset='market.trade_snapshot'
                AND definition_version='em-valueanalysis-v1' AND status='complete' AND coverage_status!='empty'
                AND json_extract(result_json,'$.rows')>0 AND json_extract(scope_json,'$.sampling')='all_trading_days'"""
            args = ()
        done = {r[0] for r in conn.execute(sql,args)}
        # Default incremental requests advance only the tail. An explicit historic
        # sample must not trigger years of unsolicited gap filling on the next run.
        start = scope.get('start',end)
        if not single and not review and not {'start','end'}.intersection(scope) and item!='sz' and not item.startswith('5'):
            prior = conn.execute("""SELECT max(b.scope_end) FROM collection_batches b
                JOIN collection_operations o ON o.operation_id=b.operation_id
                WHERE o.task_key=? AND o.mode='incremental' AND b.status='complete'
                AND b.coverage_status!='empty' AND json_extract(o.scope_json,'$.start') IS NULL
                AND json_extract(o.scope_json,'$.end') IS NULL AND coalesce(b.code,'market')=?
                AND b.scope_end<=?""",(key,item,end)).fetchone()[0]
            start = prior or end
        days = conn.execute('SELECT trade_date FROM market_trading_calendar WHERE trade_date BETWEEN ? AND ?',(start,end))
        for day, in days:
            if review or day not in done:
                tasks.append((day,item))
    return latest,sorted(tasks)


def execute(db,ref,now=None,collector=RequestCollector):
    from stock_analysis.domains.etfs import daily_sources
    from stock_analysis.domains.market.market_trade_snapshot import collect_day
    with db.connection(write=True) as conn:
        row = conn.execute("SELECT * FROM collection_operations WHERE operation_id=? AND status='running'",(ref,)).fetchone()
        if not row or row['task_key'] not in TASKS or row['worker_started_at']:
            raise ValueError('任务不存在或已领取')
        conn.execute('UPDATE collection_operations SET worker_started_at=? WHERE operation_id=?',(utc_now(),ref))
    key,scope = row['task_key'],json.loads(row['scope_json'])
    def cancelled():
        with db.connection() as conn:
            return not conn.execute("""SELECT 1 FROM collection_operations WHERE operation_id=?
                AND status='running' AND cancel_requested=0""",(ref,)).fetchone()
    http = collector(db,cancelled=cancelled)
    errors = []
    blocked = set()
    calendar_message = None
    summary = dict(returned_count=0,scope_count=0,requested_count=0)
    status = 'complete'
    try:
        http.check_cancelled()
        with db.connection() as conn:
            latest,tasks = work(conn,key,scope,now or datetime.now(ZoneInfo('Asia/Shanghai')))
        summary['scope_count'] = len(tasks)
        for day,item in tasks:
            http.check_cancelled()
            provider = 'sina' if item=='calendar' else 'eastmoney' if item=='market' else 'sse_fund' if item=='sh' or item.startswith('5') else 'szse_fund'
            if provider in blocked:
                continue
            summary.update(message=f'{day} · {item}',network_requests=http.requests)
            with db.connection(write=True) as conn:
                conn.execute('UPDATE collection_operations SET result_json=? WHERE operation_id=?',(encoded(summary),ref))
            try:
                review = scope['mode']=='review'
                if key=='trading_calendar':
                    from stock_analysis.domains.indices.calendar_refresh import refresh
                    count,calendar_message = refresh(db,ref,http,datetime.fromisoformat(day).date(),review=review)
                elif key=='daily_snapshot':
                    result = collect_day(db,ref,day,http=http,recheck=review,progress=lambda _:None)
                    count = result['rows']
                    if not count:
                        raise ValueError('来源尚无快照')
                else:
                    count = daily_sources.collect(db,ref,http,key,day,item,review,latest,
                        'active18-v1' if key=='etf_pcf' else 'exchange-list-v1')
                summary['returned_count'] += count
            except Cancelled:
                raise
            except ProviderBlocked as exc:
                blocked.add(provider)
                errors.append(f'{day} {item} {exc}')
            except Exception as exc:
                errors.append(f'{day} {item} {exc}')
                if key=='daily_snapshot':
                    break
            summary['requested_count'] += 1
        summary['remaining_count'] = len(tasks)-summary['requested_count']
        if errors:
            status = 'failed'
        summary['message'] = f"共 {len(tasks)} 段，失败 {len(errors)}，核验 {summary['returned_count']} 行" if tasks else '所选范围无待更新交易日'
        if scope['mode']=='run_day' and key=='daily_snapshot':
            summary['message'] = f'{latest} · ' + (summary['message'] if tasks else '已有完整快照，已跳过')
        if calendar_message:
            summary.update(message=calendar_message,skipped=not count)
    except Cancelled:
        status = 'cancelled'
        summary['message'] = '已停止，已提交分段保留'
    except Exception as exc:
        status = 'failed'
        errors.append(str(exc))
    summary.update(network_requests=http.requests,retries=http.retries,errors=errors[:3])
    with db.connection(write=True) as conn:
        conn.execute("""UPDATE collection_operations SET status=?,finished_at=?,result_json=?,error=?
            WHERE operation_id=? AND status='running'""",
            (status,utc_now(),encoded(summary),'; '.join(errors[:3]) or None,ref))


def watch(pipe):
    os.read(pipe.fileno(),1)
    os._exit(1)


def main():
    require_collection()
    pipe = sys.stdin.buffer
    command = json.loads(pipe.readline(65536))
    ref = command.pop('ref')
    if not re.fullmatch('daily:[a-f0-9]{32}',ref):
        raise ValueError('无效运行编号')
    if os.name!='nt':
        Thread(target=watch,args=(pipe,),daemon=True).start()
    db = Database(**command)
    with process_lock(db.path,'stock-workers',shared=True):
        execute(db,ref)


if __name__=='__main__':
    main()

