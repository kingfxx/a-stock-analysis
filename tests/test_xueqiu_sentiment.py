from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from threading import RLock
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
    now = datetime(2026, 12, 31, 8, tzinfo=ZONE)
    day = closed_day(now)
    start = boundary(day)
    ticker = "SH601919"

    class Source:
        secret = b"x"*32
        http = RequestCollector(db)

        def page(self, batch, ticker, number):
            rows = [dict(id=3, created_at=start+1000, user_id=12, retweet_status=None,
                         text='<p>继续持有 @有人 13812345678</p>'),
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
    assert not storage.ready(db)
    days = heat_report(db,"601919")["days"]
    assert len(days) == 1 and days[0]["sentiment"] == [
        dict(version_id=1,model="luna",analyzed=1,bullish=1,bearish=0,neutral=0,unknown=0)]
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM xueqiu_sentiment_inputs").fetchone()[0] == 0
        assert conn.execute("SELECT input_tokens, output_tokens FROM xueqiu_sentiment_batches").fetchone()[:] == (80,20)
        assert table_time(conn,"xueqiu_post_sentiment",{"updated_us"})[0]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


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
    with monkeypatch.context() as legacy:
        legacy.setattr(database_storage,"MIGRATIONS",database_storage.MIGRATIONS[:-1])
        db, day = setup_window(tmp_path/"upgrade.sqlite3")
        assert SentimentService(db,Provider())._classify(*storage.claim(db,floor=0))
    assert db.initialize()["schema_version"] == 71
    assert sentiment_read.report(db,"601919",day)["analyzed"] == 1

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
            conn.execute("""INSERT INTO xueqiu_posts SELECT ticker_id,?,revision,created_ms,author,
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
