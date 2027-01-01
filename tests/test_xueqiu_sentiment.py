from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from threading import Event, RLock
import pytest

from stock_analysis.collection.collection import RequestCollector, archive_source, begin_batch, finish_batch, parsed_source
from stock_analysis.collection.daily_process import reserve
from stock_analysis.domains.xueqiu import operations, pipeline, sentiment_parser, sentiment_read
from stock_analysis.domains.xueqiu.read import report as heat_report
from stock_analysis.domains.xueqiu import sentiment_storage as storage
from stock_analysis.domains.xueqiu.parser import DAY, ZONE, Post, boundary, closed_day, discussion
from stock_analysis.domains.xueqiu.sentiment import SentimentService
from stock_analysis.domains.xueqiu.storage import publish, save_rank
from stock_analysis.infrastructure.storage import Database
from stock_analysis.maintenance.maintenance import table_time


def setup_window(path):
    db = Database(path)
    db.initialize()
    return collect_window(db)


def collect_window(db):
    now = datetime(2026, 12, 31, 8, tzinfo=ZONE)
    day = closed_day(now)
    start = boundary(day)
    ticker = "SH601919"

    class Source:
        secret = b"x"*32
        http = RequestCollector(db)

        def page(self, batch, ticker, number):
            rows = [dict(id=3, created_at=start+1000, user_id=12, retweet_status=None,
                         user={"id":12,"screen_name":"测试作者"},text='<p>继续持有 @有人 13812345678</p>'),
                    dict(id=2, created_at=start, user_id=12, retweet_status=None),
                    dict(id=1, created_at=start-1, user_id=12, retweet_status=None, text="上一窗口")]
            self.sentiment_inputs = {row["id"]: sentiment_parser.sentiment_input(row,ticker) for row in rows}
            sid = archive_source(db,batch,"xueqiu","xueqiu.Fetch",{},1)
            parsed_source(db,sid)
            return discussion(dict(page=1,maxPage=1,list=rows),ticker,number,self.secret),sid

    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO ai_analysis_preferences(id,model,updated_at) VALUES(1,'luna','2026-12-31')")
        version = storage.model_version(conn)
        scope = dict(mode="window", targets=[ticker], day=day.isoformat(), sentiment=True,
                     sentiment_version=version,sentiment_budget=500)
        ref = reserve(conn,"xueqiu_heat",scope)
    assert pipeline.collect(db,ref,scope,Source(),now=lambda:now) == []
    with db.connection(write=True) as conn:
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))
        conn.execute("UPDATE ai_analysis_preferences SET model='sol'")
        assert storage.model_version(conn) != version
    return db, day.isoformat()


class Provider:
    inference_slot = RLock()

    def __init__(self, *, invalid=False):
        self.invalid = invalid

    def status(self):
        return {"plan_authorized":True}

    def infer(self, key, model, prompt, payload, stopped, **kwargs):
        assert model == "luna"
        assert payload["posts"] == [dict(id=1,target="SH601919",body="继续持有",reference=None,truncated=False)]
        return dict(model=model,response_id="resp_fixture",usage=dict(input_tokens=80,output_tokens=20),
                    text=json.dumps({"posts":[dict(id=2 if self.invalid else 1,kind="观点",stance="看多",reason="表达继续持有")]}))


def test_complete_classification_removes_input(tmp_path):
    db, day = setup_window(tmp_path/"sentiment.sqlite3")
    before = sentiment_read.report(db,"601919",day)
    assert before["total"] == 2 and before["statuses"] == {"queued":1,"no_text":1}
    assert storage.ready(db)
    worker = SentimentService(db,Provider())
    assert _run_progress(db)["display_status"] == "ai_queued"
    batch = storage.claim(db, floor=0)
    during = _run_progress(db)
    assert during["status"] == "complete" and during["display_status"] == "ai_running"
    assert during["display_finished_at"] is None and during["sentiment"]["counts"]["running"] == 1
    assert worker._classify(*batch)
    finished = _run_progress(db)
    assert finished["display_status"] == "complete" and finished["display_finished_at"]
    assert finished["sentiment"]["counts"] == {"classified":1,"no_text":1}
    report = sentiment_read.report(db,"601919",day)
    assert report["coverage_complete"] and report["analyzed"] == 1
    assert report["stances"] == {"看多":1}
    assert report["rows"][0]["reason"] == "表达继续持有"
    assert report["rows"][0]["post_url"] == "https://www.xueqiu.com/12/3"
    assert report["rows"][0]["author_name"] == "测试作者"
    assert not storage.ready(db)
    days = heat_report(db,"601919")["days"]
    assert len(days) == 1 and days[0]["sentiment"] == [
        dict(version_id=1,model="luna",analyzed=1,bullish=1,bearish=0,neutral=0,unknown=0)]
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM xueqiu_sentiment_inputs").fetchone()[0] == 0
        assert conn.execute("SELECT input_tokens, output_tokens FROM xueqiu_sentiment_batches").fetchone()[:] == (80,20)
        assert table_time(conn,"xueqiu_post_sentiment",{"updated_us"})[0]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_sentiment_filters_apply_before_pagination(tmp_path):
    db, day = setup_window(tmp_path/"filters.sqlite3")
    assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
    with db.connection(write=True) as conn:
        conn.execute("""WITH RECURSIVE ids(id) AS (VALUES(100) UNION ALL SELECT id+1 FROM ids WHERE id<152)
            INSERT INTO xueqiu_posts
            (ticker_id,post_id,revision,created_ms,author,key_id,kind,source_id,batch_id,updated_us)
            SELECT ticker_id,id,revision,created_ms+1,author,key_id,kind,source_id,batch_id,updated_us
            FROM xueqiu_posts CROSS JOIN ids WHERE post_id=3""")
        conn.execute("""INSERT INTO xueqiu_posts
            (ticker_id,post_id,revision,created_ms,author,key_id,kind,source_id,batch_id,updated_us)
            SELECT ticker_id,99,revision,created_ms-12*86400000,author,key_id,kind,source_id,batch_id,updated_us
            FROM xueqiu_posts WHERE post_id=3""")
    initial = sentiment_read.report(db,"601919",day)
    assert initial["next_offset"] == 50 and all(row["post_id"] != "3" for row in initial["rows"])
    assert initial["author_names"] == ["测试作者"]
    assert sentiment_read.report(db,"601919",day,author_name="测试作者")["matched"] == 2
    assert sentiment_read.report(db,"601919",day,author_name="试作者")["matched"] == 0
    filtered = sentiment_read.report(db,"601919",day,content_type="观点",stance="看多",author="试作者",days="7")
    assert filtered["matched"] == 1 and filtered["next_offset"] is None
    assert [row["post_id"] for row in filtered["rows"]] == ["3"]
    assert (filtered["total"], filtered["stances"]) == (initial["total"], initial["stances"])
    empty = sentiment_read.report(db,"601919",day,content_type="观点",stance="看空")
    assert empty["matched"] == 0 and empty["rows"] == []
    for days in ("30","60","all"):
        assert sentiment_read.report(db,"601919",day,days=days)["total"] == initial["total"]+1
    with pytest.raises(ValueError):
        sentiment_read.report(db,"601919",day,content_type="invalid")


def test_invalid_output_retains_body_until_expiry(tmp_path):
    db, day = setup_window(tmp_path/"sentiment.sqlite3")
    worker = SentimentService(db,Provider(invalid=True))
    assert worker._classify(*storage.claim(db,floor=0))
    with db.connection() as conn:
        expires = conn.execute("SELECT expires_us FROM xueqiu_sentiment_inputs").fetchone()[0]
    assert sentiment_read.report(db,"601919",day)["statuses"] == {"failed":1,"no_text":1}
    assert _run_progress(db)["display_status"] == "ai_partial"
    assert storage.expire(db,expires-1) == 0
    assert storage.expire(db,expires) == 1
    assert sentiment_read.report(db,"601919",day)["statuses"] == {"expired":1,"no_text":1}
    daily = heat_report(db,"601919")["days"][0]["sentiment"][0]
    assert daily["analyzed"] == 0


def test_daily_budget_stops_elapsed_after_final_inflight_batch(tmp_path):
    from stock_analysis.domains.xueqiu.codec import decode_time

    db, _ = setup_window(tmp_path/"daily-budget.sqlite3")
    with db.connection(write=True) as conn:
        ref, version, code, post, revision, sid = conn.execute("""SELECT s.batch_id, r.version_id, r.ticker_id,
            r.post_id,r.post_revision,r.first_source_id FROM xueqiu_post_sentiment r
            JOIN collection_sources s ON s.id=r.first_source_id WHERE r.status='no_text'""").fetchone()
        ref = conn.execute("SELECT operation_id FROM collection_batches WHERE id=?",(ref,)).fetchone()[0]
        conn.execute("""UPDATE collection_operations SET finished_at=started_at,
            scope_json=json_set(scope_json,'$.sentiment_budget',1) WHERE operation_id=?""",(ref,))
        storage.stage(conn,code,ref,version,[(post,revision,sid,
            sentiment_parser.sentiment_input({"text":"仍看多"},"SH601919"))],storage.clock())
    batch, _, _, rows = storage.claim(db)
    processing = _run_progress(db)
    assert processing["display_status"] == "ai_running"
    assert processing["display_finished_at"] is None
    finished = storage.clock()
    storage.completed(db,batch,rows,{1:(1,1,"继续持有")},dict(model="luna"),now=finished)
    result = _run_progress(db)
    assert result["display_status"] == "complete" and result["display_finished_at"] == decode_time(finished)
    assert result["sentiment"]["phase"] == "ai_budget" and not result["sentiment"]["active"]
    assert result["sentiment"]["counts"]["queued"] == 1
    assert not storage.ready(db)
    assert storage.claim(db) is None


def _run_progress(db):
    from stock_analysis.collection.collection_management import CollectionManagement
    manager = CollectionManagement(db,None)
    task = next(item for item in manager.read()["tasks"] if item["task_key"]=="xueqiu_heat")
    run = task["history"][0]
    detail = manager.detail("xueqiu_heat",run["operation_ref"])
    assert run["display_status"] == detail["display_status"]
    assert run["sentiment"] == detail["sentiment"]
    return run


@pytest.mark.parametrize("body,expected", [("正文",64),("股"*2200,19)])
def test_batch_size_upgrade_preserves_results_and_honors_limits(tmp_path, monkeypatch, body, expected):
    from stock_analysis.infrastructure import storage as database_storage
    metadata_sql = [sql for version, _, _, sql in database_storage._migration_files() if version in (72,73)]
    db = Database(tmp_path/"upgrade.sqlite3")
    with monkeypatch.context() as legacy:
        legacy.setattr(database_storage,"MIGRATIONS",database_storage.MIGRATIONS[:70])
        db.initialize()
        # Populate the legacy batch schema with the current collector, then remove later metadata.
        with db.connection(write=True) as conn:
            for sql in metadata_sql:
                for statement in sql.strip().rstrip(";").split(";"):
                    conn.execute(statement)
        _, day = collect_window(db)
        assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
        with db.connection(write=True) as conn:
            conn.execute("DROP TABLE xueqiu_author_profiles")
            conn.execute("ALTER TABLE xueqiu_posts DROP COLUMN link_source_id")
            conn.execute("ALTER TABLE xueqiu_posts DROP COLUMN author_user_id")
    assert db.initialize()["schema_version"] == 73
    report = sentiment_read.report(db,"601919",day)
    assert report["analyzed"] == 1 and report["rows"][0]["post_url"] is None
    start = boundary(date.fromisoformat(day))
    batch = begin_batch(db,"test","xueqiu.discussion","xueqiu")
    sid = archive_source(db,batch,"xueqiu","discussion",{},1)
    parsed, _ = discussion(dict(page=1,maxPage=1,list=[
        dict(id=3,created_at=start+1000,user={"id":12},retweet_status=None)]), "SH601919", 1, b"x"*32)
    with db.connection(write=True) as conn:
        publish(conn,"SH601919",date.fromisoformat(day),batch,True,[(parsed[0],sid)],start-1,start+1000,
                sha256(b"x"*32).hexdigest()[:16])
        row = conn.execute("SELECT revision,source_id,link_source_id FROM xueqiu_posts WHERE post_id=3").fetchall()
        assert len(row) == 1 and row[0][0] == 1 and row[0][1] != sid and row[0][2] == sid
    report = sentiment_read.report(db,"601919",day)
    assert report["analyzed"] == 1 and report["rows"][0]["post_url"] == "https://www.xueqiu.com/12/3"

    validated = operations.validate(dict(sentiment=True,sentiment_batch_size=64,sentiment_budget=72))
    with pytest.raises(ValueError):
        operations.validate(dict(sentiment=True,sentiment_batch_size=65))
    with db.connection(write=True) as conn:
        first = conn.execute("SELECT ticker_id,post_id,post_revision,first_source_id,version_id FROM xueqiu_post_sentiment "
                             "WHERE status='classified'").fetchone()
        ticker, original, revision, sid, version = first
        ref = reserve(conn,"xueqiu_heat",dict(validated,day=day,targets=["SH601919"],sentiment_version=version))
        captured = []
        for post_id in range(100,180):
            conn.execute("""INSERT INTO xueqiu_posts
                (ticker_id,post_id,revision,created_ms,author,key_id,kind,original_id,source_id,batch_id,updated_us)
                SELECT ticker_id,?,revision,created_ms,author,
                key_id,kind,original_id,source_id,batch_id,updated_us FROM xueqiu_posts
                WHERE ticker_id=? AND post_id=? AND revision=?""", (post_id,ticker,original,revision))
            captured.append((post_id,revision,sid,sentiment_parser.sentiment_input({"text":body}, "SH601919")))
        storage.stage(conn,ticker,ref,version,captured,storage.clock())
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?", (ref,))
    first_batch, _, _, rows = storage.claim(db,floor=0)
    assert len(rows) == expected
    assert sum(len(row["body"].encode()) for row in rows) <= 128000
    storage.completed(db,first_batch,rows,{i:(1,1,"表达看多") for i in range(1,expected+1)},dict(model="luna"))
    if expected == 64:
        _, _, _, remaining = storage.claim(db,floor=0)
        assert len(remaining) == 7
    with db.connection() as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_incremental_recaptures_only_missing_recent_inputs(tmp_path):
    db, day_str = setup_window(tmp_path/"recent.sqlite3")
    assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
    day = date.fromisoformat(day_str)
    now = datetime(2026,12,31,8,tzinfo=ZONE)
    ticker = "SH601919"
    start = boundary(day)
    historical = begin_batch(db,None,"xueqiu.history","xueqiu",day_str)
    sid = archive_source(db,historical,"xueqiu","xueqiu.Fetch",{},1)
    ranking = begin_batch(db,None,"xueqiu.ranking","xueqiu",day_str)
    ranking_sid = archive_source(db,ranking,"xueqiu","xueqiu.Fetch",{},1)
    secret = b"x"*32
    earlier = [Post(10,start-DAY,None,"independent",None),Post(11,start-2*DAY,None,"independent",None)]
    with db.connection(write=True) as conn:
        save_rank(conn,day,now,{ticker:"中远海控"},ranking_sid,ranking)
        for offset,post in enumerate(earlier,1):
            publish(conn,ticker,day-timedelta(days=offset),historical,True,[(post,sid)],
                    post.created-1,post.created,sha256(secret).hexdigest()[:16])
        opts = operations.validate(dict(mode="incremental",codes=[ticker],sentiment=True))
        assert opts["sentiment_budget"] == 1000
        version = storage.model_version(conn)
        scope = dict(opts,targets=[ticker],day=day_str,sentiment_version=version)
        ref = reserve(conn,"xueqiu_heat",scope)
    finish_batch(db,historical,"complete","complete")

    class Source:
        http = RequestCollector(db)
        calls = 0
        sentiment_inputs = {}

        def page(self,batch,code,number):
            self.calls += 1
            assert (code,number)==(ticker,1)
            page_sid = archive_source(db,batch,"xueqiu","xueqiu.Fetch",{},1)
            parsed_source(db,page_sid)
            posts = [Post(3,start+1000,None,"independent",None),*earlier,
                     Post(12,start-2*DAY-1,None,"independent",None)]
            self.sentiment_inputs = {p.id:sentiment_parser.sentiment_input({"text":"关注估值"},ticker) for p in posts}
            return (posts,1),page_sid

    source = Source()
    source.secret = secret
    assert pipeline.collect(db,ref,scope,source,now=lambda:now) == []
    assert source.calls == 1
    with db.connection(write=True) as conn:
        assert [tuple(row) for row in conn.execute("SELECT post_id,version_id FROM xueqiu_sentiment_inputs ORDER BY 1")] == [
            (10,version),(11,version)]
        assert conn.execute("SELECT count(*) FROM xueqiu_posts WHERE created_ms>=?", (start,)).fetchone()[0] == 2
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?", (ref,))
        followup = reserve(conn,"xueqiu_heat",scope)
    assert pipeline.collect(db,followup,scope,source,now=lambda:now) == []
    assert source.calls == 1


def test_verified_stock_can_classify_while_next_stock_collects(tmp_path,monkeypatch):
    from stock_analysis.collection import daily_process
    from stock_analysis.collection.collection_management import CollectionManagement

    db=Database(tmp_path/"overlap.sqlite3")
    db.initialize()
    now=datetime(2026,12,31,8,tzinfo=ZONE)
    day=closed_day(now)
    start=boundary(day)
    first, second = ("SH601919","SH600000")
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO ai_analysis_preferences(id,model,updated_at) VALUES(1,'luna','2026-12-31')")
        scope=dict(mode="window",sentiment=True,sentiment_budget=500,targets=[first,second],
                   day=day.isoformat(),sentiment_version=storage.model_version(conn))
        ref=reserve(conn,"xueqiu_heat",scope)
    provider_started, allow_reply = Event(), Event()

    class ConcurrentProvider(Provider):
        def infer(self,key,model,prompt,payload,stopped,**kwargs):
            provider_started.set()
            assert allow_reply.wait(5)
            return super().infer(key,model,prompt,payload,stopped,**kwargs)

    service=SentimentService(db,ConcurrentProvider())

    class Source:
        secret=b"x"*32
        http=RequestCollector(db)
        on_wait=None

        def page(self,batch,ticker,number):
            assert number==1
            if ticker==first:
                assert not storage.ready(db)
                posts=[Post(3,start+1000,None,"independent",None),Post(2,start-1,None,"independent",None)]
            else:
                self.on_wait()
                assert provider_started.wait(5)
                with db.connection() as conn:
                    assert conn.execute("SELECT status FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0]=="running"
                    assert conn.execute("SELECT ticker,complete FROM xueqiu_coverage").fetchone()[:] == (first,1)
                    assert conn.execute("SELECT status FROM xueqiu_post_sentiment").fetchone()[0]=="running"
                posts=[Post(4,start+1000,None,"independent",None)]
            sid=archive_source(db,batch,"xueqiu","xueqiu.Fetch",{},1)
            parsed_source(db,sid)
            self.sentiment_inputs={p.id:sentiment_parser.sentiment_input({"text":"继续持有"},ticker) for p in posts}
            return (posts,1),sid

    def run_collection(database, operation, *, worker, on_wait):
        assert database is db and operation==ref
        source=Source()
        source.on_wait=on_wait
        gaps=pipeline.collect(db,ref,scope,source,now=lambda:now)
        assert len(gaps)==1 and second in gaps[0]
        with db.connection(write=True) as conn:
            conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))

    monkeypatch.setattr(daily_process,"run",run_collection)
    try:
        CollectionManagement(db,None,sentiment_tick=service.tick).execute("xueqiu_heat",scope,ref)
    finally:
        allow_reply.set()
        if service.worker:
            service.stopping.set()
            service.worker.join(5)
    assert not service.active()
    with db.connection() as conn:
        assert conn.execute("SELECT post_id,status FROM xueqiu_post_sentiment").fetchone()[:] == (3,"classified")
        assert conn.execute("SELECT count(*) FROM xueqiu_post_sentiment").fetchone()[0]==1


def test_cancelled_collection_does_not_claim_more_verified_inputs(tmp_path):
    db,_=setup_window(tmp_path/"cancel.sqlite3")
    with db.connection(write=True) as conn:
        conn.execute("UPDATE collection_operations SET status='running',cancel_requested=1")
    assert not storage.ready(db)
    assert storage.claim(db,floor=0) is None


@pytest.mark.parametrize("closed,keep_id", [(True,False),(True,True),(False,False)])
def test_link_backfill_updates_only_classified_posts(tmp_path, monkeypatch, closed, keep_id):
    from stock_analysis.collection.collection_management import CollectionManagement

    db, day_str = setup_window(tmp_path/"links.sqlite3")
    assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
    db.ensure_instrument("601919")
    day = date.fromisoformat(day_str)
    start = boundary(day)
    now = datetime(2026,12,31,8,tzinfo=ZONE)
    code = "SH601919"
    monkeypatch.setenv("INVESTMENT_MODELS","0")
    params = operations.validate(dict(mode=operations.SENTIMENT_BACKFILL,codes=[code],start=day_str,
                                      end=day_str,link_only=True,sentiment=True))
    assert "sentiment" not in params
    with db.connection(write=True) as conn:
        conn.execute("DELETE FROM xueqiu_author_profiles")
        conn.execute("UPDATE xueqiu_posts SET author_user_id=NULL WHERE ?=0 OR post_id<>3",(keep_id,))
        before = [tuple(row) for row in conn.execute("SELECT * FROM xueqiu_post_sentiment")]
        ref = operations.reserve(conn,params,now)
        scope = json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0])
        coverage = conn.execute("SELECT count(*) FROM xueqiu_coverage").fetchone()[0]

    class Source:
        http = RequestCollector(db)
        secret = b"x"*32
        sentiment_enabled = True
        calls = 0

        def page(self,batch,ticker,number):
            self.calls += 1
            assert not self.sentiment_enabled
            assert (ticker,number) == (code,1)
            source = archive_source(db,batch,"xueqiu","discussion",{},1)
            parsed_source(db,source)
            rows = [dict(id=4,created_at=start+2000,user_id=12,retweet_status=None),
                    dict(id=3,created_at=start+1000,user_id=12,user={"id":12,"screen_name":"旧帖作者"},retweet_status=None),
                    dict(id=2,created_at=start,user_id=12,retweet_status=None)]
            if closed:
                rows.append(dict(id=1,created_at=start-1,user_id=12,retweet_status=None))
            return discussion(dict(page=1,maxPage=1,list=rows),ticker,number,self.secret),source

    source = Source()
    gaps = pipeline.collect(db,ref,scope,source,now=lambda:now)
    assert (gaps == []) == closed
    if not closed:
        assert "达到可见页上限" in gaps[0]
    with db.connection(write=True) as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM xueqiu_post_sentiment")] == before
        assert conn.execute("SELECT count(*) FROM xueqiu_coverage").fetchone()[0] == coverage
        assert not conn.execute("SELECT 1 FROM xueqiu_sentiment_inputs").fetchone()
        rows = conn.execute("SELECT post_id,revision,author_user_id,source_id,link_source_id FROM xueqiu_posts ORDER BY post_id").fetchall()
        assert [tuple(row)[:3] for row in rows] == [(2,1,None),(3,1,12 if closed else None)]
        assert (rows[1]["link_source_id"] is not None) == (closed and not keep_id)
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))
    detail = CollectionManagement(db,None).detail("xueqiu_heat",ref)
    assert "sentiment" not in detail
    assert detail.get("display_status",detail["status"]) == "complete"
    stock = detail["link_backfill"]["stocks"][0]
    assert (stock["updated"],stock["targets"]) == (int(closed),1)
    if not closed:
        assert stock["error"] == gaps[0]
    if closed:
        detail = sentiment_read.report(db,"601919",day_str)["rows"][0]
        assert detail["post_url"] == "https://www.xueqiu.com/12/3"
        assert detail["author_name"] == "旧帖作者"
        with db.connection(write=True) as conn:
            retry = operations.reserve(conn,params,now)
        assert pipeline.collect(db,retry,scope,source,now=lambda:now) == []
        assert source.calls == 1


def test_history_backfill_reuses_results_and_reports_source_limit(tmp_path):
    from stock_analysis.collection.collection_management import CollectionManagement

    db, day_str = setup_window(tmp_path/"backfill.sqlite3")
    assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
    db.ensure_instrument("601919")
    day=date.fromisoformat(day_str)
    now=datetime(2026,12,31,8,tzinfo=ZONE)
    code="SH601919"
    previous=day-timedelta(days=1)
    oldest=day-timedelta(days=3)
    with pytest.raises(ValueError):
        operations.validate(dict(mode=operations.SENTIMENT_BACKFILL),scheduled=True)
    with db.connection(write=True) as conn:
        default=operations.reserve(conn,operations.validate(dict(mode=operations.SENTIMENT_BACKFILL,codes=[code])),now)
        resolved=json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(default,)).fetchone()[0])
        assert resolved["start"]==(day-timedelta(days=13)).isoformat()
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(default,))
        opts=operations.validate(dict(mode=operations.SENTIMENT_BACKFILL,codes=[code],start=oldest.isoformat(),end=day_str))
        ref=operations.reserve(conn,opts,now)
        scope=json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0])

    class Source:
        http=RequestCollector(db)
        secret=b"x"*32
        calls=0

        def page(self,batch,ticker,number):
            self.calls+=1
            assert (ticker,number)==(code,1)
            sid=archive_source(db,batch,"xueqiu","xueqiu.Fetch",{},1)
            parsed_source(db,sid)
            posts=[Post(24,boundary(previous)+1,None,"independent",None),
                   Post(23,boundary(previous)-1,None,"independent",None)]
            self.sentiment_inputs={p.id:sentiment_parser.sentiment_input({"text":"继续持有"},code) for p in posts}
            return (posts,1),sid

    source=Source()
    assert "达到可见页上限" in pipeline.collect(db,ref,scope,source,now=lambda:now)[0]
    assert source.calls==1
    detail=CollectionManagement(db,None).detail("xueqiu_heat",ref)["sentiment"]
    assert detail["counts"]=={"queued":1}
    job=detail["backfill"]["stocks"][0]
    assert job["reused"]==[day_str] and job["verified"]==[previous.isoformat()] and job["unverified"]==2
    assert job["unverified_ranges"]==[(oldest.isoformat(),(oldest+timedelta(days=1)).isoformat())]
    with db.connection(write=True) as conn:
        assert conn.execute("SELECT post_id FROM xueqiu_sentiment_inputs").fetchone()[0]==24
        assert conn.execute("SELECT count(*) FROM xueqiu_sentiment_batches").fetchone()[0]==1
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id=?",(ref,))
        repeat=operations.reserve(conn,dict(opts,start=previous.isoformat()),now)
        repeat_scope=json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(repeat,)).fetchone()[0])
    assert pipeline.collect(db,repeat,repeat_scope,source,now=lambda:now)==[]
    assert source.calls==1
    with db.connection() as conn:
        assert conn.execute("SELECT status FROM collection_batches WHERE operation_id=?",(repeat,)).fetchone()[0]=="reused"
