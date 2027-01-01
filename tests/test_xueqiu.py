from datetime import datetime, timedelta
import json
import pytest

from stock_analysis.collection.collection import archive_source, parsed_source, RequestCollector, ProviderBlocked, begin_batch
from stock_analysis.collection.collection_management import CollectionManagement
from stock_analysis.infrastructure.storage import Database
from stock_analysis.domains.xueqiu import parser, pipeline, operations, storage
from test_collection_provider_pacing import Clock, Session, Response


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path/"heat.sqlite3")
    db.initialize()
    return db


def test_refusal(db, monkeypatch):
    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    b = begin_batch(db,"test","xueqiu.home","xueqiu")
    clock = Clock()
    for status, delay in [(567,300),(403,300),(429,800)]:
        session = Session(clock,[Response(status,headers={"Retry-After":str(delay if status==429 else 20)})])
        http = RequestCollector(db,session=session,clock=clock.time,sleep=clock.sleep)
        with pytest.raises(ProviderBlocked):
            http.get(b,"xueqiu","xueqiu.home","https://xueqiu.com/")
        until = datetime.fromisoformat(http.state("xueqiu")["cooldown_until"]).timestamp()
        assert until == clock.time()+delay
        clock.sleep(delay)
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM collection_sources WHERE file_path IS NULL AND raw_sha256 IS NULL AND raw_bytes IS NULL").fetchone()[0]==3


@pytest.mark.parametrize("message", ["请重新登录","请求过于频繁","参数错误"])
def test_error_envelope(db,monkeypatch,message):
    import requests
    from stock_analysis.domains.xueqiu.browser import classify_error
    from stock_analysis.collection.collection import SourceRequestFailed
    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    r=requests.Response()
    r.status_code=400
    r.challenge=False
    r._content=json.dumps(dict(error_code="1234",error_description=message)).encode()
    classify_error(r)
    assert r.content==b"" and r.source_error_code=="1234"
    b=begin_batch(db,"test","xueqiu.history","xueqiu")
    clock=Clock()
    http=RequestCollector(db,session=Session(clock,[r]),clock=clock.time,sleep=clock.sleep)
    with pytest.raises(SourceRequestFailed if message=="参数错误" else ProviderBlocked):
        http.get(b,"xueqiu","xueqiu.XHR","https://www.xueqiu.com/")


def test_management(db):
    manager=CollectionManagement(db,None)
    task=next(t for t in manager.read()["tasks"] if t["task_key"]=="xueqiu_heat")
    assert not task["schedule"]["enabled"] and task["schedule"]["local_time"]=="07:00"
    assert (task["sentiment"]["default_budget"],task["sentiment"]["max_budget"]) == (1000,10_000)
    manager.configure("xueqiu_heat",dict(enabled=True,local_time="07:00",params={"mode":"incremental"}))
    with pytest.raises(ValueError):
        manager.configure("xueqiu_heat",dict(local_time="07:01"))
    with db.connection() as conn:
        assert not conn.execute("SELECT * FROM collection_operations").fetchall()


@pytest.mark.parametrize("scheduled", [False, True])
def test_daily_sentiment_budget_accepts_up_to_ten_thousand(scheduled):
    params = dict(sentiment=True,sentiment_budget=10_000)
    assert operations.validate(params,scheduled=scheduled)["sentiment_budget"] == 10_000
    with pytest.raises(ValueError,match="10,000"):
        operations.validate(dict(params,sentiment_budget=10_001),scheduled=scheduled)


def test_ai_scope_is_resolved_separately_from_collection(db):
    manager=CollectionManagement(db,None)
    ids=[db.ensure_instrument(code) for code in ("601919","600000","000001")]
    with db.connection(write=True) as conn:
        group=conn.execute("INSERT INTO stock_groups(name,position) VALUES('只分析海控及非采集股',0)").lastrowid
        conn.executemany("INSERT INTO stock_group_members(group_id,instrument_id) VALUES(?,?)",
                        [(group,ids[0]),(group,ids[2])])
    config=dict(codes=["SH601919","SH600000"],sentiment=True,sentiment_groups=[group],sentiment_codes=["SZ000001"],
                sentiment_budget=765,sentiment_batch_size=32)
    saved=manager.configure("xueqiu_heat",dict(schedule_key=None,params=config))
    assert saved["params"]["sentiment_groups"] == [group]
    assert saved["params"]["sentiment_codes"] == ["SZ000001"]
    with db.connection(write=True) as conn:
        for params, expected in [
            (saved["params"], ["SH601919"]),
            (operations.validate(dict(codes=config["codes"],sentiment=True)), config["codes"][::-1]),
            (operations.validate(dict(codes=config["codes"],sentiment=True,sentiment_groups=[group+1])), []),
        ]:
            ref=manager.reserve(conn,"xueqiu_heat",params)
            scope=json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0])
            assert scope["targets"] == sorted(config["codes"])
            assert scope["sentiment_targets"] == expected
            conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))


@pytest.mark.parametrize("delay",[0,163])
def test_windows(db,delay):
    now=datetime(2026,12,26,7,tzinfo=parser.ZONE)
    day=parser.closed_day(now)
    assert day.isoformat()=="2026-12-25"
    assert parser.closed_day(now-timedelta(milliseconds=1))==day-timedelta(days=1)
    start=parser.boundary(day)
    names={"SH601919":"海控","SZ000001":"平安","SH600000":"浦发","SZ300750":"宁德"}
    class Fake:
        http=RequestCollector(db)
        secret=b"a"*32
        def sid(self,b):
            sid=archive_source(db,b,"xueqiu","xueqiu.test",{},1)
            parsed_source(db,sid)
            return sid
        def ranking(self,b):
            return names,self.sid(b)
        def page(self,b,t,p):
            assert t!="SZ300750"
            rows=[dict(id=i+1,created_at=start+n,user_id=12,retweet_status=None)
                  for i,n in enumerate([parser.DAY,0,-1])]
            return parser.discussion(dict(page=p,maxPage=1,list=rows),t,p,self.secret),self.sid(b)
    with db.connection(write=True) as conn:
        ref=operations.reserve(conn,operations.validate({}),now)
    now+=timedelta(minutes=delay)
    scope=dict(day=day.isoformat(),targets=[],mode="incremental")
    assert not pipeline.collect(db,ref,scope,Fake(),lambda:now)
    assert not pipeline.collect(db,ref,dict(scope,mode="review"),Fake(),lambda:now)
    with db.connection() as conn:
        assert storage.frozen(conn,day)==([] if delay else list(names)[:3])
        assert storage.frozen(conn,day,manual=True)==list(names)[:3]
        assert conn.execute("SELECT count(*) FROM xueqiu_rankings").fetchone()[0]==4
        assert conn.execute("SELECT count(*) FROM xueqiu_posts WHERE created_ms=?",(start,)).fetchone()[0]==3
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    from stock_analysis.domains.xueqiu.read import report
    result=report(db,"601919")["days"][0]
    assert result["board"][0]["official"] == (delay==0)
    assert result["scores"]["SH601919"]["median"]==100


def test_scores():
    from stock_analysis.domains.xueqiu.metrics import measures
    counts=dict(a=[435,347,314],b=[172,143,132],c=[457,311,209],d=[68,50,38])
    bases,scores=measures(counts,"abc")
    assert round(scores["d"]["mean"],1)==18.4
    assert round(scores["d"]["median"],1)==16.6
    assert sum(scores[k]["mean"] for k in "abc")==pytest.approx(300)
    assert measures(counts,"ab")[1]["d"]["mean"] is None
    assert measures(dict(a=[0,0,0],b=[0,0,0],c=[1,1,1]),"abc")[1]["a"]["median"] is None


def test_public_coverage(db):
    from stock_analysis.domains.xueqiu.read import report
    assert report(db,"601919")["days"]==[]
    day=datetime(2026,12,25).date()
    b=begin_batch(db,"test","xueqiu.discussion","xueqiu")
    sid=archive_source(db,b,"xueqiu","discussion",{},1)
    start=parser.boundary(day)
    with db.connection(write=True) as conn:
        storage.publish(conn,"SH601919",day,b,True,[(parser.Post(1,start,b"x"*32,"independent",None),sid)],
                        start-1,start,"v1")
        storage.publish(conn,"SH600000",day,b,True,[],start-1,start,"v1")
    row=report(db,"601919")["days"][0]
    assert row["scores"]["SH601919"]["values"]==[1,1,1]
    assert row["scores"]["SH600000"]["values"]==[0,0,0]
    assert row["category"]=="日历未知"



def test_heat_price_returns_use_previous_session_without_filling_gaps(db):
    from datetime import date
    from stock_analysis.domains.stocks.price_service import PriceService
    from stock_analysis.domains.xueqiu.read import report

    closes = {"2026-12-24":10,"2026-12-25":11,"2026-12-28":11,"2026-12-30":9,"2026-12-31":9.9}
    history = [dict(date=day,close=value,open=value,high=value,low=value,volume=10,
                    raw=[day,str(value),str(value),str(value),str(value),"10"]) for day,value in closes.items()]
    service = PriceService(db,fetcher=lambda *args: history)
    service.ensure("601919",today=date(2027,1,1))
    batch = begin_batch(db,"test","xueqiu.discussion","xueqiu")
    with db.connection(write=True) as conn:
        conn.executemany("INSERT INTO market_trading_calendar VALUES(?)",
                         [(day,) for day in sorted(set(closes)|{"2026-12-29"})])
        for day in (date(2026,12,25),date(2026,12,31)):
            start = parser.boundary(day)
            storage.publish(conn,"SH601919",day,batch,True,[],start-1,start,"v1")
    assert report(db,"601919")["prices"] == {
        "2026-12-25":[11,10],"2026-12-28":[11,0],"2026-12-30":[9,None],"2026-12-31":[9.9,10],
    }
    assert report(db,"600000")["prices"] == {}


def test_watch_ranking_merges_batches_by_window_day(db):
    from stock_analysis.domains.xueqiu.read import report
    day = datetime(2026,12,29).date()
    start = parser.boundary(day)
    first = begin_batch(db,"group","xueqiu.discussion","xueqiu")
    later = begin_batch(db,"single","xueqiu.history","xueqiu")
    with db.connection(write=True) as conn:
        for ticker in ("SH601919","SZ300750","SH600606"):
            storage.publish(conn,ticker,day,first,ticker!="SH600606",[],start-1,start,"v1")
        storage.publish(conn,"SZ300750",day,later,True,[],None,None,"v1","请求失败")
        storage.publish(conn,"SZ300999",day,later,True,[],start-1,start,"v1")
        storage.publish(conn,"SZ300999",day-timedelta(days=1),later,True,[],
                        start-parser.DAY-1,start,"v1")
    previous,current = report(db,"601919")["days"]
    assert previous["watch"] == ["SZ300999"]
    assert current["watch"] == ["SH601919","SZ300750","SZ300999"]
    assert current["scores"]["SZ300750"]["values"] == [0,0,0]


def test_transport_rules():
    from stock_analysis.domains.xueqiu.browser import allowed, challenge
    assert allowed("https://www.xueqiu.com/S/SH601919","Document")
    assert allowed("https://www.xueqiu.com/query/v1/symbol/search/status.json","XHR")
    assert not allowed("https://www.xueqiu.com/statuses/ai_disclose/list.json","XHR")
    assert not allowed("https://127.0.0.1/S/SH601919","Document")
    assert not allowed("https://www.xueqiu.com@intranet/S/SH601919","Document")
    assert challenge("<title>安全验证</title>")
    assert not challenge("<title>雪球</title>")


def test_script_requests_do_not_revalidate_disabled_cache(db, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from stock_analysis.domains.xueqiu.browser import Browser

    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    batch = begin_batch(db,"test","xueqiu.discussion","xueqiu")
    browser = Browser(db,db.path.parent,lambda:False)
    browser.loop.close()
    sent = []

    async def run():
        browser.loop = asyncio.get_running_loop()
        browser.batch = batch
        browser.lock = asyncio.Lock()
        browser.page = SimpleNamespace(is_closed=lambda:False)

        async def send(method, options):
            sent.append((method,options))
            if method == "Fetch.continueRequest":
                browser.pending["script"].set_result(dict(responseStatusCode=200))
            if method == "Fetch.getResponseBody":
                return dict(body="void 0;",base64Encoded=False)

        browser.cdp = SimpleNamespace(send=send)
        await browser.paused(dict(requestId="script",resourceType="Script",request={
            "method":"GET","url":"https://assets.imedao.com/fixture.js",
            "headers":{"Accept":"*/*","If-None-Match":'"old"',"IF-MODIFIED-SINCE":"old"},
        }))

    asyncio.run(run())
    assert not browser.failure
    assert sent[0] == ("Fetch.continueRequest",dict(requestId="script",interceptResponse=True,
                                                   headers=[dict(name="Accept",value="*/*")]))
    with db.connection() as conn:
        assert tuple(conn.execute("SELECT http_status,parse_status,file_path FROM collection_sources").fetchone()) == (
            200,"complete",None)


def test_capture_and_order():
    from stock_analysis.domains.xueqiu.parser import discussion,validate_order
    t=1798549569570
    rows=[dict(id=1,created_at=t,user_id=7,retweet_status_id=0),
          dict(id=2,created_at=t-1,user_id=7,retweet_status_id=5),
          dict(id=3,created_at=t-2,user_id=-1)]
    data=dict(page=1,maxPage=4,list=rows,symbol="SH601919")
    (a,b,c),_=discussion(data,"SH601919",1,b"x"*32)
    assert a.author==b.author and isinstance(a.author,bytes) and len(a.author)==32 and c.author is None
    assert a.kind=="independent" and b.kind=="reference" and c.kind=="unknown"
    seen=set()
    assert validate_order([a,b],seen,t)==t-1
    with pytest.raises(ValueError):
        validate_order([b],seen,t)
    with pytest.raises(ValueError):
        validate_order([b,a],set(),t)
    for invalid in (dict(page=2),dict(symbol="SH600000"),dict(list=[])):
        with pytest.raises(ValueError):
            discussion(dict(data,**invalid),"SH601919",1,b"x"*32)



def test_redirect_and_refusal_are_distinct(db,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from stock_analysis.domains.xueqiu.browser import Browser, LoginRequired
    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    async def run():
        batch=begin_batch(db,"test","xueqiu.home","xueqiu")
        br=Browser(db,db.path.parent,lambda:False)
        br.loop.close()
        clock=Clock()
        br.http=RequestCollector(db,session=Session(clock,[Response(301),Response(567)]),
                                 clock=clock.time,sleep=clock.sleep)
        br.batch=batch
        br.lock=asyncio.Lock()
        br.page=SimpleNamespace(is_closed=lambda:False)
        actions=[]
        async def send(action,options):
            actions.append(action)
        br.cdp=SimpleNamespace(send=send)
        def event(path):
            return dict(requestId=path,resourceType="Document",
                        request=dict(method="GET",url="https://www.xueqiu.com/"+path))
        await br.paused(event(""))
        assert not br.failure and actions==["Fetch.continueResponse"]
        await br.paused(event("S/SH601919"))
        assert isinstance(br.failure,ProviderBlocked)
        await br.paused(event("S/SH600000"))
        assert br.http.requests==2 and actions[-1]=="Fetch.failRequest"
        assert not isinstance(br.failure,LoginRequired)
        with db.connection() as conn:
            assert [tuple(r) for r in conn.execute("SELECT http_status,parse_status,file_path FROM collection_sources ORDER BY id")]==[(301,"complete",None),(567,"failed",None)]
    asyncio.run(run())



@pytest.mark.parametrize("status", [400, 503])
def test_next_stock_after_request_failure(db, monkeypatch, status):
    import asyncio
    from types import SimpleNamespace
    from stock_analysis.domains.xueqiu.browser import Browser, LoginRequired
    from stock_analysis.collection.collection import SourceRequestFailed, Cancelled

    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    first, second = [begin_batch(db,"test","xueqiu.history","xueqiu") for _ in range(2)]
    clock = Clock()
    session = Session(clock, [Response(status), Response(200)])
    br = Browser(db, db.path.parent, lambda:False)
    br.loop.close()
    br.http = RequestCollector(db,session=session,clock=clock.time,sleep=clock.sleep)

    async def run():
        async def send(*args):
            pass
        async def goto(url, **kwargs):
            await br.paused(dict(requestId=str(br.batch), resourceType="Document",
                                 request=dict(method="GET",url=url)))
        br.lock = asyncio.Lock()
        br.cdp = SimpleNamespace(send=send)
        br.page = SimpleNamespace(goto=goto, is_closed=lambda:False)
        with pytest.raises(SourceRequestFailed, match=str(status)):
            await br.navigate(first, "/S/SH605499")
        with pytest.raises(SourceRequestFailed):
            await br.navigate(first, "/S/SH605499")
        await br.navigate(second, "/S/SZ300750")
        assert br.failure is None and len(session.calls)==2
        assert session.calls[1]>session.calls[0]
        for error in (ProviderBlocked, LoginRequired, Cancelled, RuntimeError):
            br.failure = error("stop")
            with pytest.raises(error):
                await br.navigate(first, "/S/SZ300999")
        assert len(session.calls)==2
    asyncio.run(run())
    with db.connection() as conn:
        assert list(map(tuple,conn.execute("SELECT batch_id,http_status FROM collection_sources ORDER BY id"))) == [
            (first,status),(second,200)]


def test_missing_profile_child_is_offline(db, tmp_path, monkeypatch):
    monkeypatch.setenv("INVESTMENT_XUEQIU_PROFILE",str(tmp_path/"absent"))
    manager=CollectionManagement(db,None)
    params=operations.validate({"mode":"check"})
    with db.connection(write=True) as conn:
        ref=manager.reserve(conn,"xueqiu_heat",params)
    manager.execute("xueqiu_heat",params,ref)
    with db.connection() as conn:
        status,error=conn.execute("SELECT status,error FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()
        assert status=="failed" and "登录" in error
        assert not conn.execute("SELECT 1 FROM collection_sources").fetchone()



def test_heat_denial_probe(db,monkeypatch):
    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    clock=Clock()
    b=begin_batch(db,"test","xueqiu.home","xueqiu")
    def run(response,healthy=False):
        http=RequestCollector(db,session=Session(clock,[response]),clock=clock.time,sleep=clock.sleep)
        http.get(b,"xueqiu","xueqiu.home","https://www.xueqiu.com/",expect="html",
                 healthy_response=lambda _:healthy)
        return http
    bad=Response(200,b"<title>captcha</title>")
    bad.challenge=True
    with pytest.raises(ProviderBlocked):
        run(bad)
    with pytest.raises(ProviderBlocked):
        run(Response(),True)
    clock.sleep(300)
    with pytest.raises(ProviderBlocked):
        run(Response())
    clock.sleep(300)
    assert not run(Response(),True).state("xueqiu")["cooldown_until"]
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM collection_sources").fetchone()[0]==3


def test_rank_freeze_and_late_observation(db):
    day=datetime(2026,12,25).date()
    end=datetime(2026,12,26,7,tzinfo=parser.ZONE)
    b=begin_batch(db,"test","xueqiu.ranking","xueqiu")
    names={"SH601919":"海控","SZ000001":"平安","SH600000":"浦发"}
    for i,minute in enumerate((15,14,14)):
        sid=archive_source(db,b,"xueqiu","ranking",{},i+1)
        with db.connection(write=True) as conn:
            assert storage.save_rank(conn,day,end+timedelta(minutes=minute),names,sid,b)==(i==1)
            assert storage.frozen(conn,day)==(list(names) if i else [])



def test_history_gap_does_not_publish_residual(db):
    day=datetime(2026,12,25).date()
    start=parser.boundary(day)
    t="SH601919"
    b=begin_batch(db,"test","xueqiu.history","xueqiu")
    sid=archive_source(db,b,"xueqiu","history",{},1)
    class Pages:
        http=RequestCollector(db)
        def page(self,batch,ticker,page):
            assert page==1 and ticker==t
            return ([parser.Post(1,start-1,b"x"*32,"independent",None),
                     parser.Post(2,start-parser.DAY-1,b"x"*32,"reference",1)],1),sid
    gap=pipeline.scan_pages(db,"test",b,t,day,Pages(),lambda:datetime(2026,12,26,7,tzinfo=parser.ZONE),
                            "v1",followed=True,history=True)
    assert gap
    with db.connection() as conn:
        assert [tuple(r) for r in conn.execute("SELECT day,complete FROM xueqiu_coverage ORDER BY day")]==[
            ("2026-12-23",0),("2026-12-24",1)]
        assert [r[0] for r in conn.execute("SELECT post_id FROM xueqiu_posts")]==[1]


@pytest.mark.parametrize("invalid", [False, True])
def test_compact_upgrade(tmp_path, monkeypatch, invalid):
    from stock_analysis.infrastructure import storage as schema
    from stock_analysis.maintenance.maintenance import MaintenanceService, table_time
    from stock_analysis.domains.xueqiu.codec import decode_ticker

    db = Database(tmp_path / "upgrade.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS", schema.MIGRATIONS[:67])
        db.initialize()
        day = datetime(2026, 12, 25).date()
        start = parser.boundary(day)
        stamp = "2026-12-25T10:05:00.001037+00:00"
        batch = begin_batch(db, "test", "xueqiu.discussion", "xueqiu")
        sid = archive_source(db, batch, "xueqiu", "discussion", {}, 1)
        with db.connection(write=True) as conn:
            conn.executemany("INSERT INTO xueqiu_posts VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
                ("SZ000001", 1, 1, start, None, "v1", "unknown", None, sid, batch, stamp),
                ("SZ000001", 1, 2, start, "zz" if invalid else "ab"*32, "v2", "reference", 42, sid, batch, stamp)])
    if invalid:
        with pytest.raises(ValueError):
            db.initialize()
        monkeypatch.setattr(schema, "MIGRATIONS", schema.MIGRATIONS[:67])
        with db.connection() as conn:
            assert conn.execute("SELECT count(ticker) FROM xueqiu_posts").fetchone()[0] == 2
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 67
        return
    db.initialize()
    with db.connection(write=True) as conn:
        storage.publish(conn, "SZ000001", day, batch, True,
                        [(parser.Post(1, start, b"\xab"*32, "reference", 42), sid)], start-1, start, "v2")
        rows = conn.execute("""SELECT ticker_id,author,version,kind,source_id,batch_id
            FROM xueqiu_posts JOIN xueqiu_author_keys ON key_id=id ORDER BY revision""").fetchall()
        assert [(decode_ticker(r[0]), *r[1:]) for r in rows] == [
            ("SZ000001", None, "v1", 0, sid, batch), ("SZ000001", b"\xab"*32, "v2", 2, sid, batch)]
    tables = {r["name"]: r for r in MaintenanceService(db).read()["tables"]}
    for name in ("xueqiu_posts", "xueqiu_author_keys"):
        row = tables[name]
        assert row["category"] == "雪球热度" and row["rows"] == 2
        assert row["total_bytes"] > 0 and row["updated_at"]
    assert tables["xueqiu_posts"]["updated_at"] == stamp
    with db.connection(write=True) as conn:
        conn.execute("DELETE FROM xueqiu_posts")
        assert table_time(conn, "xueqiu_posts", ["updated_us"])[0] is None


def test_revisions(db):
    day=datetime(2026,12,25).date()
    start=parser.boundary(day)
    for i,kind in enumerate(["unknown","unknown","reference"]):
        b=begin_batch(db,"test","xueqiu.discussion","xueqiu")
        sid=archive_source(db,b,"xueqiu","discussion",{},1)
        with db.connection(write=True) as conn:
            storage.publish(conn,"SH601919",day,b,True,[(parser.Post(1,start,b"x"*32,kind,None),sid)],
                            start-1,start,"v1")
    with db.connection() as conn:
        assert [tuple(r) for r in conn.execute("SELECT revision,kind FROM xueqiu_posts ORDER BY revision")]==[
            (1,0),(2,2)]



def test_public_author_names_follow_verified_observations(db):
    from stock_analysis.maintenance.maintenance import MaintenanceService

    day = datetime(2026,12,25).date()
    start = parser.boundary(day)
    ticker = "SH601919"
    observations = []
    for page, name in enumerate(("旧昵称","新昵称",None),1):
        batch = begin_batch(db,"test","xueqiu.discussion","xueqiu")
        source = archive_source(db,batch,"xueqiu","discussion",{"page":page},1)
        posts, _ = parser.discussion(dict(page=1,maxPage=1,list=[
            dict(id=1,created_at=start,user_id=12,user={"id":12,"screen_name":name},retweet_status=None),
            dict(id=2,created_at=start,user={"id":12,"screen_name":name},retweet_status=None),
            dict(id=3,created_at=start,user_id=13,user={"id":14,"screen_name":"其他作者"},retweet_status=None),
        ]),ticker,1,b"x"*32)
        observations.append((posts,source,batch))
    for posts, source, batch in (observations[1],observations[0],observations[2]):
        with db.connection(write=True) as conn:
            storage.publish(conn,ticker,day,batch,True,[(post,source) for post in posts],start-1,start,"v1")
    with db.connection() as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM xueqiu_author_profiles")] == [
            (12,"新昵称",observations[1][1])]
        assert conn.execute("SELECT count(*) FROM xueqiu_posts").fetchone()[0] == 3
        assert not conn.execute("PRAGMA foreign_key_check(xueqiu_author_profiles)").fetchall()
    tables = {row["name"]:row for row in MaintenanceService(db).read()["tables"]}
    row = tables["xueqiu_author_profiles"]
    assert row["rows"] == 1 and row["category"] == "雪球热度" and row["total_bytes"] > 0
    assert row["updated_at"] and row["time_basis"].startswith("collection_sources.obtained_at")


def test_board_matches_observed_exchange(db):
    import asyncio
    from types import SimpleNamespace
    from stock_analysis.domains.xueqiu.source import Source
    b=begin_batch(db,"test","xueqiu.ranking","xueqiu")
    sid=archive_source(db,b,"xueqiu","ranking",{},1)
    rows=[(1,"SH601919","海控"),(2,"SZ000001","平安"),(3,"SH600000","浦发")]
    class Panel:
        async def evaluate(self,script):
            return rows
    async def ignore(*args):
        return True
    observed=("/v5/stock/hot_stock/list.json",{"type":"22"},{"data":{"items":[{"symbol":r[1]} for r in rows]}},sid)
    br=SimpleNamespace(page=SimpleNamespace(locator=lambda _:SimpleNamespace(first=Panel())),
                       navigate=ignore,failure=None,http=RequestCollector(db),observed=[observed])
    src=Source(br,b"x"*32)
    src.require_login=src.select_board=ignore
    assert list(asyncio.run(src.board(b))[0])==[r[1] for r in rows]
    observed[1]["type"]="12"
    with pytest.raises(ValueError):
        asyncio.run(src.board(b))
    observed[1]["type"]="22"
    observed[2]["data"]["items"].reverse()
    with pytest.raises(ValueError):
        asyncio.run(src.board(b))



def test_daily_request_failure_skips_only_failed_stock_history(db):
    from stock_analysis.collection.collection import SourceRequestFailed

    now = datetime(2026,12,26,7,tzinfo=parser.ZONE)
    day = parser.closed_day(now)
    start = parser.boundary(day)
    names = {"SH605499":"东鹏饮料", "SZ300750":"宁德时代", "SZ300999":"金龙鱼"}
    seen = []

    class Pages:
        secret = b"a"*32
        http = RequestCollector(db)

        def ranking(self, batch):
            return names, archive_source(db,batch,"xueqiu","ranking",{},1)

        def page(self,batch,ticker,page):
            seen.append(ticker)
            if ticker == "SH605499":
                raise SourceRequestFailed("HTTP 400")
            sid = archive_source(db,batch,"xueqiu","discussion",{},1)
            posts = [parser.Post(i,start-i*parser.DAY-1,None,"unknown",None) for i in range(2)]
            return (posts,1),sid

    with db.connection(write=True) as conn:
        ref = operations.reserve(conn,operations.validate({}),now)
    scope = dict(day=day.isoformat(),targets=list(names),mode="incremental")
    gaps = pipeline.collect(db,ref,scope,Pages(),lambda:now)
    assert "HTTP 400" in gaps[0]
    assert seen == [*names, "SZ300750", "SZ300999"]
    with db.connection() as conn:
        assert dict(conn.execute("SELECT ticker,sum(complete) FROM xueqiu_coverage GROUP BY ticker")) == {
            "SH605499":0, "SZ300750":2, "SZ300999":2}


def test_first_history_separate_from_daily(db):
    from stock_analysis.collection.collection import finish_batch
    day=datetime(2026,12,25).date()
    t="SH601919"
    b=begin_batch(db,"test","xueqiu.discussion","xueqiu")
    with db.connection(write=True) as conn:
        storage.publish(conn,t,day,b,True,[],parser.boundary(day)-1,parser.boundary(day),"v1")
    finish_batch(db,b,"complete","complete")
    with db.connection() as conn:
        assert storage.missing_since(conn,t,day+timedelta(days=1)) is None
    h=begin_batch(db,"test","xueqiu.history","xueqiu")
    with db.connection(write=True) as conn:
        storage.publish(conn,t,day-timedelta(days=1),h,True,[],None,None,"v1","达到可见页上限")
    finish_batch(db,h,"complete","partial")
    with db.connection() as conn:
        assert storage.missing_since(conn,t,day+timedelta(days=3))==day+timedelta(days=1)



@pytest.mark.parametrize("stuck",[False,True])
def test_moving_pages(db,stuck):
    day=datetime(2026,12,25).date()
    t=parser.boundary(day)
    b=begin_batch(db,"test","xueqiu.discussion","xueqiu")
    class Pages:
        http=RequestCollector(db)
        def page(self,batch,ticker,page):
            assert page<=4
            ids=[1,2] if page==1 or stuck else [1,2,3,3,4]
            posts=[parser.Post(i,t+3-i,b"a"*32,"independent",None) for i in ids]
            sid=archive_source(db,b,"xueqiu","discussion",dict(page=page),1)
            return (posts,5+page),sid
    gap=pipeline.scan_pages(db,"test",b,"SH601919",day,Pages(),lambda:datetime(2026,12,26,7,tzinfo=parser.ZONE),
                            "v1",followed=True)
    with db.connection() as c:
        rows=c.execute("SELECT post_id,source_id FROM xueqiu_posts ORDER BY post_id").fetchall()
        result=json.loads(c.execute("SELECT result_json FROM collection_batches WHERE id=?",(b,)).fetchone()[0])
        if stuck:
            assert not rows and "连续三页" in gap and result["pages"]==4
        else:
            assert not gap and result["duplicates"]==3
            assert [r[0] for r in rows]==[1,2,3]
            assert rows[0][1]==rows[1][1]!=rows[2][1]
