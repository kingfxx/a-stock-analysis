"""Run via stdin only inside the recreated, isolated NAS test container."""
import asyncio
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from stock_analysis.collection.collection import begin_batch, finish_batch, parsed_source, ProviderBlocked, LoginExpired
from stock_analysis.domains.xueqiu import browser, profile_guard as guard
from stock_analysis.domains.xueqiu.parser import discussion, unique_page, ZONE
from stock_analysis.domains.xueqiu.source import Source
from stock_analysis.domains.xueqiu.worker import secret_key
from stock_analysis.infrastructure.storage import Database

SYMBOL = "SH601919"
ENDPOINT = "/query/v1/symbol/search/status.json"
original = browser.allowed


def limited(url, kind):
    if not original(url, kind):
        return False
    u = urlsplit(url)
    if kind == "Document":
        return u.path == "/S/" + SYMBOL
    if kind == "Script":
        return True
    q = parse_qs(u.query)
    return (u.path == ENDPOINT and q.get("symbol") == [SYMBOL]
            and (q.get("source"), q.get("page")) in ((["all"],["1"]),(["user"],["1"]),(["user"],["2"])))


async def inspect_pages(br, batch, key):
    src = Source(br, key)
    await br.navigate(batch, "/S/" + SYMBOL)
    await src.wait_for_list("all", SYMBOL, 1)
    await src.require_login()
    await br.page.locator(".stock-timeline-tabs a").filter(has_text="讨论").first.click(timeout=15000)
    seen, authors, results = {}, set(), []
    for number in (1, 2):
        params, payload, sid = await src.wait_for_list("user", SYMBOL, number)
        try:
            posts, pages = discussion(payload, SYMBOL, number, key)
            fresh = unique_page(posts, seen)
            if not fresh:
                raise ValueError("duplicate page")
        except Exception:
            parsed_source(br.http.db, sid, error="讨论页校验失败")
            raise
        parsed_source(br.http.db, sid, fields=["post_id","created_ms","kind","author"])
        authors.update(p.author for p in fresh if p.author)
        stamp = lambda ms: datetime.fromtimestamp(ms/1000,ZONE).isoformat(timespec="seconds")
        results.append(dict(page=number, count=len(posts), new=len(fresh), source_id=sid,
                            oldest=stamp(min(p.created for p in posts)), newest=stamp(max(p.created for p in posts)),
                            kinds=dict(Counter(p.kind for p in posts)),has_next=pages>number))
        if number == 1:
            if pages < 2:
                raise ValueError("no next page")
            next_page = br.page.get_by_text("下一页",exact=True).filter(visible=True)
            if await next_page.count() == 1:
                method = "next_button"
                await next_page.click(timeout=12000)
            else:
                method = "page_fetch"
                await br.page.evaluate("""url=>{
                    const u=new URL(url);
                    if(u.origin!==location.origin || u.pathname!=='/query/v1/symbol/search/status.json'
                       || u.searchParams.get('symbol')!=='SH601919'||u.searchParams.get('source')!=='user')throw Error();
                    u.searchParams.set('page','2');
                    fetch(u,{credentials:'same-origin',redirect:'error'}).catch(()=>{});
                }""",br.discussion_url)
    await src.require_login()
    if br.failure:
        raise br.failure
    return dict(symbol=SYMBOL,verified=True,method=method,pages=results,distinct_posts=len(seen),
                distinct_known_authors=len(authors),requests=br.http.requests)


def run():
    assert os.environ.get("INVESTMENT_SCHEDULES") == "0"
    assert Path("/run/secrets/xq-rebuild-test").is_file()
    db = Database()
    with guard.exclusive():
        with db.connection() as conn:
            assert not guard.cooldown(conn)
            assert not conn.execute("SELECT 1 FROM collection_operations WHERE status='running'").fetchone()
        state = guard.state()
        assert state.get("status") == "valid" and state["boot"] != guard.boot_id()
        key = secret_key(guard.ROOT,db)
        batch = begin_batch(db,None,"xueqiu.discussion","xueqiu",domain="xueqiu",
                            scope=dict(code=SYMBOL,evidence_mode="metadata_only",pages=[1,2]))
        try:
            with patch.object(browser,"allowed",limited), browser.Browser(db,browser.profile(),lambda:False) as br:
                result=br.call(inspect_pages(br,batch,key))
        except Exception as exc:
            if isinstance(exc,(LoginExpired,browser.LoginRequired)):
                guard.record("expired",True)
            finish_batch(db,batch,"failed",error=type(exc).__name__)
            print("stopped",type(exc).__name__)
        else:
            guard.record("valid",True)
            finish_batch(db,batch,"complete",coverage="partial",result=result)
            print(json.dumps(result))
        with db.connection() as conn:
            print("sources",list(map(tuple,conn.execute("""SELECT dataset,http_status,parse_status,count(*),count(file_path)
                FROM collection_sources WHERE batch_id=? GROUP BY 1,2,3""",(batch,)))))
            print("cooldown",bool(guard.cooldown(conn)))


if __name__ == "__main__":
    run()
