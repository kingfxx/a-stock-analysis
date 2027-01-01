"""Registry and ownership of one disposable process per daily collection."""
import json
import os
import subprocess
import sys
from uuid import uuid4

from stock_analysis.infrastructure.process_coordination import child_lifetime
from stock_analysis.infrastructure.storage import utc_now
from stock_analysis.paths import PROJECT_ROOT
from stock_analysis.domains.etfs.active_funds import NAMES

TASKS = {
    'trading_calendar': dict(name='沪深交易日历',group='全市场',providers=['sina']),
    'etf_pcf': dict(name='主动 ETF 申赎清单',group='ETF',providers=['sse_fund','szse_fund']),
    'etf_shares': dict(name='全市场 ETF 每日份额',group='ETF',providers=['sse_fund','szse_fund']),
    'daily_snapshot': dict(name='全市场股票日频快照',group='全市场',providers=['eastmoney']),
}
CODES = tuple(NAMES)


def reserve(conn,key,params):
    if conn.execute("SELECT 1 FROM collection_operations WHERE status='running' AND task_key<>'stocks'").fetchone():
        raise ValueError('已有采集任务运行中')
    ref = 'daily:'+uuid4().hex
    scope = dict(params)
    if key=='etf_pcf':
        scope['codes'] = CODES
    conn.execute("""INSERT INTO collection_operations(operation_id,task_key,mode,scope_json,status,started_at)
        VALUES(?,?,?,?,'running',?)""",(ref,key,params['mode'],json.dumps(scope),utc_now()))
    return ref


def run(db,ref, *, worker='stock_analysis.collection.daily_worker', on_wait=None):
    payload = json.dumps(dict(ref=ref,path=str(db.path.resolve()),journal_mode=db.journal_mode,
                              busy_timeout_ms=db.busy_timeout_ms)).encode('ascii')+b'\n'
    with child_lifetime() as attach:
        with subprocess.Popen([sys.executable,'-m',worker],
                stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,cwd=PROJECT_ROOT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0) as child:
            try:
                attach(child.pid)
                if sys.stdout is not None:
                    print(f'日频采集子进程启动 {ref} PID {child.pid}',flush=True)
                child.stdin.write(payload)
                child.stdin.flush()
                if on_wait is None:
                    status = child.wait()
                else:
                    while True:
                        try:
                            status = child.wait(timeout=5)
                            break
                        except subprocess.TimeoutExpired:
                            on_wait()
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
    with db.connection() as conn:
        row = conn.execute('SELECT status,error FROM collection_operations WHERE operation_id=?',(ref,)).fetchone()
    if sys.stdout is not None:
        print(f"日频采集子进程退出 {ref} PID {child.pid} exit={status} {row['status']}",flush=True)
    if status or row['status']=='running':
        raise RuntimeError(row['error'] or f'日频采集子进程异常退出 {status}')

