import json
from datetime import datetime

import pytest

from stock_analysis.collection.collection import archive_source, begin_batch, finish_batch, parsed_source
from stock_analysis.collection.collection_management import CollectionManagement, validate_params
from stock_analysis.collection import daily_process, daily_worker
from stock_analysis.domains.etfs.daily_parsers import pcf, sh_shares, sz_history
from stock_analysis.domains.market import market_trade_snapshot as market
from stock_analysis.infrastructure.storage import Database
from stock_analysis.maintenance.maintenance import table_time


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path/'daily.sqlite3')
    database.initialize()
    with database.connection(write=True) as c:
        c.executemany('INSERT INTO market_trading_calendar VALUES(?)',
                      [('2026-12-21',),('2026-12-22',),('2026-12-31',)])
    return database


def xml(code):
    return f"""<PCFFile xmlns="http://ts.szse.cn/Fund"><SecurityID>{code}</SecurityID>
        <TradingDay>20261222</TradingDay><PreTradingDay>20261221</PreTradingDay>
        <CreationRedemptionUnit>2000000.00</CreationRedemptionUnit><RecordNum>1</RecordNum>
        <TotalRecordNum>2</TotalRecordNum><Components>
        <Component><UnderlyingSecurityID>159900</UnderlyingSecurityID>
        <UnderlyingSecurityIDSource>102</UnderlyingSecurityIDSource><UnderlyingSymbol>现金</UnderlyingSymbol>
        <ComponentShare>0.00</ComponentShare><SubstituteFlag>2</SubstituteFlag></Component>
        <Component><UnderlyingSecurityID>600000</UnderlyingSecurityID>
        <UnderlyingSecurityIDSource>101</UnderlyingSecurityIDSource><UnderlyingSymbol>证券</UnderlyingSymbol>
        <ComponentShare>100</ComponentShare><SubstituteFlag>1</SubstituteFlag></Component>
        </Components></PCFFile>""".encode()


def test_fields_and_dates():
    raw = xml('158900')
    header,rows = pcf(raw,'158900','2026-12-22')
    assert header[1]==2000000 and rows[0][3:5]==(1,0) and rows[1][4]==100
    for bad in (raw.replace(b'20261222',b'20261223'),raw.replace(b'>2</Total',b'>1</Total'),
                raw.replace(b'>100<',b'><'),raw.replace(b'158900',b'158903')):
        with pytest.raises(ValueError):
            pcf(bad,'158900','2026-12-22')
    payload = dict(result=[dict(SEC_CODE='581000',TOT_VOL='172401.75',STAT_DATE='2026-12-21')],
                   pageHelp=dict(total=1))
    assert sh_shares(payload,'2026-12-21')=={'581000':1724017500}
    with pytest.raises(ValueError):
        sh_shares(payload,'2026-12-22')
    hist = [dict(metadata=dict(catalogid='fund_jjgm',cols=dict(current_size='万份'),recordcount=1),
                 data=[dict(fund_code='158900',size_date='2026-12-21',current_size='102,804.49')])]
    assert sz_history(hist,'158900','2026-12-21')=={'158900':1028044900}


def test_real_worker_replays_and_skips(db):
    code = '158900'
    batch = begin_batch(db,'fixture','verification.sz','szse_fund')
    sid = archive_source(db,batch,'szse_fund','verification.sz',dict(url='/pcf_158900_20261222.xml'),
                         1,raw=xml(code))
    parsed_source(db,sid)
    finish_batch(db,batch,'complete')
    manager = CollectionManagement(db,None)
    params = dict(mode='incremental',start='2026-12-22',end='2026-12-22')
    for n in range(2):
        with db.connection(write=True) as c:
            ref = manager.reserve(c,'etf_pcf',params)
            c.execute("UPDATE collection_operations SET scope_json=json_set(scope_json,'$.codes',json_array(?)) WHERE operation_id=?",(code,ref))
        daily_process.run(db,ref)
        with db.connection() as c:
            row = c.execute('SELECT * FROM collection_operations WHERE operation_id=?',(ref,)).fetchone()
            assert row['status']=='complete',row['error']
            result = json.loads(row['result_json'])
            assert result['network_requests']==0 and result['scope_count']==1-n
            assert c.execute('SELECT count(*) FROM etf_pcf_components').fetchone()[0]==2
            assert c.execute('SELECT count(*) FROM collection_sources WHERE reused_source_id=?',(sid,)).fetchone()[0]==1
            assert table_time(c,'etf_pcf_components',[])[0]
            assert not c.execute('PRAGMA foreign_key_check').fetchall()


@pytest.mark.parametrize('key',daily_process.TASKS)
def test_schedule_cancel_and_recovery(db,key):
    manager = CollectionManagement(db,None)
    params = validate_params(key,{},scheduled=True)
    with pytest.raises(ValueError):
        validate_params(key,dict(start='2026-12-21'),scheduled=True)
    with db.connection(write=True) as c:
        ref = manager.reserve(c,key,params)
        with pytest.raises(ValueError):
            manager.reserve(c,key,params)
    manager.cancel(key)
    daily_worker.execute(db,ref)
    with db.connection(write=True) as c:
        assert c.execute('SELECT status FROM collection_operations WHERE operation_id=?',(ref,)).fetchone()[0]=='cancelled'
        ref = manager.reserve(c,key,params)
    manager.recover()
    with db.connection() as c:
        assert c.execute('SELECT status FROM collection_operations WHERE operation_id=?',(ref,)).fetchone()[0]=='failed'
        assert not c.execute('SELECT 1 FROM collection_sources').fetchone()


def test_market_reuses_quarter(db):
    day='2026-12-21'
    batch=begin_batch(db,'quarter',market.DATASET,'eastmoney',day,day,
        scope=dict(sampling='quarter_end',market_scope='source_returned_SH_SZ_BJ_securities',columns='ALL'),
        parser_version=market.PARSER,definition_version=market.DEFINITION)
    finish_batch(db,batch,'complete',result=dict(rows=10,count=10))
    assert market.collect_day(db,'daily:fixture',day,http=object())['skipped']
    with db.connection() as c:
        latest,tasks=daily_worker.work(c,'daily_snapshot',dict(mode='incremental'),datetime(2026,12,22,14))
        assert tasks==[(latest,'market')] and latest==day



def test_exchange_calendar_only(db,monkeypatch):
    from stock_analysis.collection.collection_management import ZONE,next_check
    from stock_analysis.collection.schedules import read
    manager=CollectionManagement(db,None)
    rule=dict(frequency='daily',daily_mode='trading')
    command=dict(enabled=True,local_time='08:45',rule=rule,params=dict(mode='incremental'))
    saved=manager.configure('indices',dict(command,enabled=False))
    assert saved['rule']==rule
    manager.configure('etf_pcf',command)
    def local(day,time):
        return datetime.fromisoformat(f'2026-12-{day}T{time}').replace(tzinfo=ZONE)
    with db.connection(write=True) as c:
        c.execute("UPDATE collection_schedules SET updated_at='2026-12-01T00:00:00+00:00'")
        schedule=read(c,'etf_pcf')[0]
        assert next_check(schedule,local(22,'09:00'),c)==local(31,'08:45').isoformat()
        assert next_check(schedule,local(31,'09:00'),c) is None
    calls=[]
    def record(key,params,ref):
        calls.append(key)
        with db.connection(write=True) as c:
            c.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))
    monkeypatch.setattr(manager,'execute',record)
    for day,time in [(22,'08:44'),(23,'09:00'),(26,'10:00'),(31,'08:44')]:
        manager.tick(now=local(day,time))
    assert not calls
    manager.tick(now=local(31,'08:45'))
    manager.tick(now=local(31,'09:00'))
    manager.tick(now=datetime(2027,1,4,10,tzinfo=ZONE))
    assert calls==['etf_pcf']


def test_run_day_weekly_slot_and_holiday_skip(db, monkeypatch):
    from stock_analysis.collection.collection_management import ZONE
    manager = CollectionManagement(db, None)
    params = dict(mode='run_day')
    for key in ('daily_snapshot', 'etf_shares', 'etf_pcf'):
        assert validate_params(key, params, scheduled=True) == params
        with pytest.raises(ValueError):
            validate_params(key, dict(params, start='2026-12-21'))
    with pytest.raises(ValueError):
        validate_params('trading_calendar', params)
    manager.configure('daily_snapshot', dict(enabled=True, local_time='18:00',
                      rule=dict(frequency='weekly', weekdays=[4]), params=params))
    with db.connection(write=True) as c:
        c.execute("UPDATE collection_schedules SET updated_at='2026-12-01T00:00:00+00:00'")
        c.executemany('INSERT INTO market_trading_calendar VALUES(?)',
                      [('2026-12-24',), ('2026-12-28',)])
        assert daily_worker.work(c,'daily_snapshot',params,datetime(2026,12,28,18))[1]==[('2026-12-28','market')]
        assert daily_worker.work(c,'daily_snapshot',params,datetime(2026,12,28,12))[1]==[('2026-12-24','market')]
    now = datetime(2026,12,28,19,tzinfo=ZONE)
    refs = []
    monkeypatch.setattr(manager,'execute',lambda key, params, ref: refs.append(ref))
    manager.tick(now=now)
    with db.connection() as c:
        scope=json.loads(c.execute('SELECT scope_json FROM collection_operations WHERE operation_id=?',refs).fetchone()[0])
        assert scope['schedule_slot']=='2026-12-25'
        assert daily_worker.work(c,'daily_snapshot',scope,now)==('2026-12-24',[('2026-12-24','market')])
    batch=begin_batch(db,'quarter',market.DATASET,'eastmoney','2026-12-24','2026-12-24',
        scope=dict(sampling='quarter_end',market_scope='source_returned_SH_SZ_BJ_securities',columns='ALL'),
        parser_version=market.PARSER,definition_version=market.DEFINITION)
    finish_batch(db,batch,'complete',result=dict(rows=10,count=10))
    with db.connection() as c:
        assert daily_worker.work(c,'daily_snapshot',scope,now)==('2026-12-24',[])
def test_process_wait_callback_runs_before_collector_exits(db,monkeypatch):
    from contextlib import nullcontext
    from io import BytesIO
    from subprocess import TimeoutExpired

    with db.connection(write=True) as conn:
        ref=daily_process.reserve(conn,"trading_calendar",dict(mode="incremental"))

    class Process:
        pid=1
        stdin=BytesIO()
        status=None

        def wait(self, timeout=None):
            assert timeout==5
            if not ticks:
                raise TimeoutExpired("collection",timeout)
            with db.connection(write=True) as conn:
                conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))
            self.status=0
            return self.status

        def poll(self):
            return self.status

    child=Process()
    ticks=[]
    monkeypatch.setattr(daily_process,"child_lifetime",lambda:nullcontext(lambda pid:None))
    monkeypatch.setattr(daily_process.subprocess,"Popen",lambda *args,**kwargs:nullcontext(child))

    def on_wait():
        assert child.poll() is None
        with db.connection() as conn:
            assert conn.execute("SELECT status FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0]=="running"
        ticks.append(True)

    daily_process.run(db,ref,on_wait=on_wait)
    assert ticks==[True]
