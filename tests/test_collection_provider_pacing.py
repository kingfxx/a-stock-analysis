import json
import sqlite3
import subprocess
import sys
from concurrent.futures import Future

import pytest

from stock_analysis.collection.collection import (PacingPolicy, ProviderBlocked, RequestCollector,
    begin_batch)
from stock_analysis.infrastructure.storage import Database


@pytest.fixture(autouse=True)
def simulated_transport_only(monkeypatch):
    # Tests supply a mock session/SDK. The Docker profile's real gate stays closed.
    monkeypatch.setattr('stock_analysis.collection.collection.require_collection', lambda: None)


@pytest.mark.parametrize('concurrency',[1,2])
def test_reservation_error_releases_slots_while_traceback_is_retained(tmp_path,monkeypatch,concurrency):
    db,_,_,session,collector=setup(tmp_path)
    def fail(state):raise sqlite3.OperationalError('injected database is locked')
    monkeypatch.setattr(collector,'save_state',fail)
    retained=Future()
    try:
        policy=collector.policy_for('csindex',index_parallel=True) if concurrency==2 else PacingPolicy()
        collector.reserve_slot('sina',policy)
    except sqlite3.OperationalError as exc:
        retained.set_exception(exc)
    assert retained.done() and not session.calls
    script='''
import sys
from pathlib import Path
from stock_analysis.infrastructure.storage import instance_lock
for slot in (0,1):
    with instance_lock(Path(sys.argv[1])/'collection_sources'/f'provider-sina-slot-{slot}'):pass
'''
    result=subprocess.run([sys.executable,'-c',script,str(db.path.parent)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr
    assert retained.exception().__traceback__ is not None


class Clock:
    def __init__(self): self.value=1_800_000_000.0
    def time(self): return self.value
    def sleep(self,seconds): self.value+=seconds


class Response:
    def __init__(self,status=200,body=b'{"data":[]} ',headers=None):
        self.status_code=status;self.content=body;self.text=body.decode();self.headers=headers or {'Content-Type':'application/json'}
    def json(self): return json.loads(self.text)


class Session:
    def __init__(self,clock,responses=None): self.clock=clock;self.responses=iter(responses or []);self.calls=[]
    def get(self,*args,**kwargs):
        self.calls.append(self.clock.time())
        try: return next(self.responses)
        except StopIteration: return Response()


def setup(tmp_path,*,responses=None,policy=None):
    db=Database(tmp_path/'pacing.sqlite3');db.initialize()
    batch=begin_batch(db,'test-op','test.dataset','cninfo')
    clock=Clock();session=Session(clock,responses)
    collector=RequestCollector(db,session=session,policy=policy,clock=clock.time,sleep=clock.sleep,uniform=lambda *_:0)
    return db,batch,clock,session,collector


def test_provider_specific_policy_cannot_be_used_as_global_policy(tmp_path):
    db=Database(tmp_path/'policy.sqlite3');db.initialize()
    with pytest.raises(ValueError):
        RequestCollector(db,policy=RequestCollector(db).policy_for('cninfo'))


def call(collector,batch,provider='cninfo',*,stock_fast=False):
    return collector.get(batch,provider,'test.dataset','https://example.test/data',expect='json',stock_fast=stock_fast)


def test_cninfo_get_uses_two_second_interval_and_no_twentieth_request_rest(tmp_path):
    _,batch,clock,session,collector=setup(tmp_path)
    for _ in range(21): call(collector,batch)
    assert [b-a for a,b in zip(session.calls,session.calls[1:])] == [2]*20
    assert collector.report()['provider_policies']['cninfo']['interval']==2
    assert collector.report()['provider_policies']['cninfo']['window_requests']==30


@pytest.mark.parametrize('transport',['get','invoke'])
def test_cninfo_window_crosses_collectors_and_stock_fast_does_not_bypass(tmp_path,transport):
    db,batch,clock,session,collector=setup(tmp_path)
    initial=clock.value
    state=collector.state('cninfo')
    state['budget_json']=json.dumps({'starts':[clock.value-10]*30,'ready_at':clock.value,'count':30})
    collector.save_state(state)
    second=RequestCollector(db,session=session,clock=clock.time,sleep=clock.sleep,uniform=lambda *_:0)
    if transport=='get':
        call(second,batch,stock_fast=True)
    else:
        class SdkResponse:
            status_code=200;headers={'Content-Type':'application/json'};text=''
        response=SdkResponse()
        second.invoke(batch,'cninfo','test.dataset',{'method':'POST'},lambda:response,
            serialize=lambda _:b'{}',response_of=lambda _:response)
    sent_at=session.calls[0] if transport=='get' else clock.value
    assert sent_at>=initial+50


def test_cninfo_invoke_shares_pacing_and_policy_with_get(tmp_path):
    _,batch,clock,session,collector=setup(tmp_path)
    call(collector,batch)
    at=[]
    class SdkResponse:
        status_code=200
        headers={'Content-Type':'application/json'}
        text=''
    sdk=SdkResponse()
    collector.invoke(batch,'cninfo','test.dataset',{'method':'POST'},lambda:(at.append(clock.time()) or sdk),
        serialize=lambda _:b'{}',response_of=lambda _:sdk)
    assert at[0]-session.calls[0]==2


def test_cninfo_denial_cools_down_and_other_provider_keeps_default_policy(tmp_path):
    denied=Response(403,b'{"data":[]}',{'Content-Type':'application/json','Retry-After':'7200'})
    db,batch,clock,session,collector=setup(tmp_path,responses=[denied])
    with pytest.raises(ProviderBlocked): call(collector,batch)
    state=collector.state('cninfo')
    deadline=__import__('datetime').datetime.fromisoformat(state['cooldown_until']).timestamp()
    assert deadline-clock.value>=7200
    assert json.loads(state['budget_json'])['count']==1
    stock_batch=begin_batch(db,'test-stock','stock.dataset','sina')
    stock_session=Session(clock)
    stock=RequestCollector(db,session=stock_session,clock=clock.time,sleep=clock.sleep,uniform=lambda *_:0)
    call(stock,stock_batch,'sina',stock_fast=False)
    call(stock,stock_batch,'sina',stock_fast=False)
    assert stock_session.calls[1]-stock_session.calls[0]>=10
    assert stock.policy_for('sina')==PacingPolicy()


def test_repeated_cninfo_denial_extends_cooldown(tmp_path):
    denied=Response(403,b'{"data":[]}')
    db,batch,clock,session,collector=setup(tmp_path,responses=[denied])
    with pytest.raises(ProviderBlocked): call(collector,batch)
    first=collector.state('cninfo')
    first_deadline=__import__('datetime').datetime.fromisoformat(first['cooldown_until']).timestamp()
    clock.value=first_deadline+1
    again=RequestCollector(db,session=Session(clock,[denied]),clock=clock.time,sleep=clock.sleep,uniform=lambda *_:0)
    with pytest.raises(ProviderBlocked): call(again,batch)
    state=again.state('cninfo')
    deadline=__import__('datetime').datetime.fromisoformat(state['cooldown_until']).timestamp()
    assert state['denials']==2
    assert deadline-clock.value>=7200


def test_non_cninfo_stock_fast_still_skips_interval_and_window(tmp_path):
    _,batch,clock,session,collector=setup(tmp_path)
    # Create a source batch whose provider matches the stock request below.
    with collector.db.connection(write=True) as conn:
        conn.execute("UPDATE collection_batches SET source_system='sina' WHERE id=?",(batch,))
    call(collector,batch,'sina',stock_fast=True)
    call(collector,batch,'sina',stock_fast=True)
    assert session.calls[1]==session.calls[0]


@pytest.mark.parametrize('provider',['mot','sse'])
def test_shipping_interval_rest_and_budget_survive_new_collector(tmp_path,provider):
    db,_,clock,session,collector=setup(tmp_path)
    batch=begin_batch(db,'shipping-op','shipping.page',provider)
    collector.uniform=lambda a,b:a
    for _ in range(20):call(collector,batch,provider)
    resumed=RequestCollector(db,session=session,clock=clock.time,sleep=clock.sleep,uniform=lambda a,b:a)
    call(resumed,batch,provider)
    assert [b-a for a,b in zip(session.calls,session.calls[1:])]==[2]*19+[12]
    assert json.loads(resumed.state(provider)['budget_json'])['count']==21
    policy=resumed.policy_for(provider)
    assert (policy.interval,policy.jitter,policy.window_requests,policy.max_concurrency)==(2,3,30,1)
    assert resumed.report()['provider_policies']['shipping']['rest_min']==10
    assert resumed.policy_for('other')==PacingPolicy()
    with pytest.raises(ValueError):RequestCollector(db,policy=policy)
    with pytest.raises(ValueError):resumed.policy_for(provider,index_parallel=True)


@pytest.mark.parametrize('provider',['mot','sse'])
def test_shipping_existing_window_and_denial_still_apply(tmp_path,provider):
    db,_,clock,session,collector=setup(tmp_path)
    batch=begin_batch(db,'shipping-op','shipping.page',provider)
    state=collector.state(provider)
    state['budget_json']=json.dumps({'starts':[clock.value-10]*30,'ready_at':clock.value,'count':30})
    collector.save_state(state);initial=clock.value
    call(collector,batch,provider)
    assert session.calls[0]>=initial+50
    denied=Session(clock,[Response(429,b'{}',{'Retry-After':'7200'})])
    resumed=RequestCollector(db,session=denied,clock=clock.time,sleep=clock.sleep,uniform=lambda a,b:a)
    with pytest.raises(ProviderBlocked):call(resumed,batch,provider)
    deadline=__import__('datetime').datetime.fromisoformat(resumed.state(provider)['cooldown_until']).timestamp()
    assert deadline-clock.value>=7200
    with pytest.raises(ProviderBlocked):call(resumed,batch,provider)
    assert len(denied.calls)==1


@pytest.mark.parametrize('change',[{'interval':1},{'jitter':2},{'window_requests':60},{'max_concurrency':2},{'rest_min':0}])
def test_shipping_policy_rejects_unapproved_values(change):
    values=dict(interval=2,jitter=3,window=60,window_requests=30,rest_every=20,
                rest_min=10,rest_max=10,cooldown=3600,provider='shipping',max_concurrency=1)
    values.update(change)
    with pytest.raises(ValueError):PacingPolicy(**values)
