"""Account transport and key continuity tests. No external browser profile or network."""
import asyncio
from hashlib import sha256
from types import SimpleNamespace
import pytest

from stock_analysis.domains.xueqiu import profile_guard, login_worker, browser
from stock_analysis.domains.xueqiu.source import Source
from stock_analysis.domains.xueqiu.worker import secret_key
from stock_analysis.infrastructure.storage import Database
from stock_analysis.collection.collection import RequestCollector, begin_batch, archive_source


def test_desktop_agent_and_restricted_login():
    ua = "Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/156.0.0.0 Safari/537.36"
    assert browser.desktop_user_agent(ua) == ua.replace("HeadlessChrome", "Chrome")
    origin = "https://www.xueqiu.com"
    assert login_worker.permitted(origin+"/uc_passport/account/login/qrcode/create", "POST", "XHR")
    for url in ("http://127.0.0.1/", "https://www.xueqiu.com@localhost/", origin+"/S/SH601919",
                origin+"/query/v1/symbol/search/status.json", origin+"/account/login/../admin",
                "https://stock.xueqiu.com/v5/stock/hot_stock/list.json"):
        for kind in ("Document","XHR","Image"):
            assert not login_worker.permitted(url,"GET",kind)


def test_key_cannot_be_replaced(tmp_path):
    db = Database(tmp_path/"test.db")
    db.initialize()
    key = secret_key(tmp_path, db)
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO xueqiu_author_keys(version,updated_at) VALUES(?,?)",
                     (sha256(key).hexdigest()[:16],"2026-12-30"))
    assert secret_key(tmp_path, db) == key
    path = tmp_path/"author-v1.key"
    path.write_bytes(bytes(32))
    with pytest.raises(ValueError):
        secret_key(tmp_path, db)
    path.unlink()
    with pytest.raises(ValueError):
        secret_key(tmp_path, db)
    assert not path.exists()


def test_ten_post_response_via_page_navigation(tmp_path):
    db = Database(tmp_path/"test.db")
    db.initialize()
    batch = begin_batch(db, None, "xueqiu.discussion", "xueqiu")
    ticker = "SH601919"
    calls = []
    br = SimpleNamespace(http=RequestCollector(db), observed=[], failure=None, discussion_url=None)
    path = "/query/v1/symbol/search/status.json"
    def observe(source, count):
        params = dict(source=source, symbol=ticker, page="1", sort="time", count=str(count))
        payload = dict(page=1, maxPage=2, symbol=ticker, list=[
            dict(id=i+1, user_id=i+2, created_at=1780000000000-i, retweet_status=None) for i in range(count)])
        sid = archive_source(db, batch, "xueqiu", "discussion",params,1)
        br.observed.append((path,params,payload,sid))

    async def navigate(b, location):
        calls.append(location)
        assert b == batch
        observe("all",10)

    class Tab:
        def locator(self, selector):
            return self
        def filter(self, **options):
            assert options["has_text"]=="讨论"
            return self
        first=property(lambda self:self)
        async def click(self, **kwargs):
            observe("user",10)
            br.discussion_url="https://www.xueqiu.com"+path
        async def evaluate(self, script, args=None):
            if args is None:
                return True
            assert args == [br.discussion_url,1]
            calls.append("page fetch 20")
            observe("user",20)

    br.navigate,br.page=navigate,Tab()
    (rows, maximum),_=asyncio.run(Source(br,b"a"*32).read_page(batch,ticker,1))
    assert calls==["/S/SH601919","page fetch 20"]
    assert len(rows)==20 and maximum==2 and br.verified


def test_account_ownership_and_replay(monkeypatch):
    from stock_analysis.domains.xueqiu.account import Account
    monkeypatch.setattr(profile_guard,"enabled",lambda:True)
    account=Account()
    account.child=object()
    account.owner="owner"
    account.ticket="window"
    account.seq=2
    for user, ticket, seq in [("other","window",2),("owner","foreign",2),("owner","window",1)]:
        with pytest.raises(ValueError, match="窗口已失效"):
            account.command(None,user,dict(action="frame",ticket=ticket,seq=seq))


def test_interactive_entry_refusal_counted_once(tmp_path,monkeypatch):
    from stock_analysis.domains.xueqiu.login_landing import open_landing
    from stock_analysis.collection.collection import ProviderBlocked
    monkeypatch.setattr("stock_analysis.collection.collection.require_collection",lambda:None)
    db=Database(tmp_path/"test.db")
    db.initialize()
    blocked=[]
    def navigate(*args, **kwargs):
        blocked.append(("访问受限","900",429))
        raise RuntimeError()
    with pytest.raises(ProviderBlocked):
        open_landing(SimpleNamespace(goto=navigate),db,blocked)
    assert not blocked
    with db.connection() as conn:
        assert tuple(conn.execute("select denials, reason from collection_provider_state").fetchone())==(1,"HTTP 429")
        assert tuple(conn.execute("select http_status,file_path,parse_status from collection_sources").fetchone())==(429,None,"failed")


def test_qr_endpoints_are_method_specific():
    base = "https://www.xueqiu.com/snb/provider/"
    assert login_worker.permitted(base+"generate-qr-code","POST","XHR")
    assert login_worker.permitted(base+"query-qr-code-state","GET","XHR")
    assert not login_worker.permitted(base+"generate-qr-code","GET","XHR")
    assert not login_worker.permitted(base+"query-qr-code-state","POST","XHR")
    assert not login_worker.permitted(base+"other","POST","XHR")


def test_account_window_layout_and_cancel():
    from pathlib import Path
    from playwright.sync_api import sync_playwright, expect
    web=Path(__file__).resolve().parents[1]/"web"
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page(viewport={"width":1100,"height":680})
            page.set_content('<article><h3>雪球热度</h3></article>')
            for file in ("shared/research-theme.css","features/maintenance/maintenance.css"):
                page.add_style_tag(path=web/file)
            page.add_script_tag(path=web/"features/maintenance/xueqiu-account.js")
            page.evaluate("""()=>{
                window.DashboardTime={format:()=> '未记录'};
                window.sent=[];
                const image=document.createElement('canvas');
                image.width=520;image.height=540;
                window.fetch=async(url,request)=>{
                    const command=JSON.parse(request.body);
                    sent.push(command.action);
                    return {ok:true,json:async()=> command.action==='cancel'?{}:{
                        ticket:'synthetic',seq:sent.length,card:true,frame:image.toDataURL().split(',')[1]}};
                };
                window.refresh=()=>renderXueqiuAccount(document.querySelector('article'),
                    {account:{ready:true,status:'new',storage:'正常',key:'未生成'}},'synthetic',false,refresh);
                refresh();
            }""")
            for theme in ("dark","light"):
                page.evaluate("theme=>document.documentElement.dataset.researchTheme=theme",theme)
                page.get_by_text("首次登录",exact=True).click()
                modal=page.locator("dialog")
                expect(modal).to_be_visible()
                expect(modal.locator("img")).to_have_attribute("src", __import__("re").compile("data:image/png.*"))
                assert modal.evaluate("el=>el.scrollHeight<=el.clientHeight && el.scrollWidth<=el.clientWidth")
                modal.get_by_text("取消",exact=True).click()
                expect(modal).to_have_count(0)
                assert page.evaluate("sent.at(-1)")== "cancel"
            page.evaluate("""()=>{
                window.fetch=async(url,request)=>({ok:true,json:async()=>
                    JSON.parse(request.body).action==='check'?{ticket:'synthetic',seq:1,verifying:true}:{done:true,message:'已登录'}});
            }""")
            page.get_by_text("检查登录状态",exact=True).click()
            output=page.locator(".xq-account output")
            expect(output).to_contain_text("已等待")
            page.evaluate("refresh()")
            expect(output).to_contain_text("来源限速")
            expect(output).to_have_text("已登录")
        finally:
            browser.close()


def test_document_only_login_evidence():
    from playwright.async_api import async_playwright

    async def exercise():
        async with async_playwright() as pw:
            edge = await pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = await edge.new_page()
                await page.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body="<html></html>"))
                await page.goto("https://www.xueqiu.com/")
                for flag, uid, expected in [(1, 123, "valid"), (0, None, "expired"), (None, None, "unknown"),
                                             (1, None, "unknown"), (0, 123, "unknown"), (1, -1, "unknown")]:
                    await page.evaluate("([f,i])=>{window.SNOWMAN_LOGIN=f;window.SNOWMAN_USER={id:i}}", [flag,uid])
                    br=SimpleNamespace(account_only=True, page=page, http=None)
                    src=Source(br,None)
                    if expected=="valid":
                        await src.require_login()
                        assert br.verified
                    elif expected=="expired":
                        with pytest.raises(browser.LoginRequired):
                            await src.require_login()
                    else:
                        with pytest.raises(RuntimeError,match="未提供明确"):
                            await src.require_login()
                await page.goto("https://other.test/")
                await page.evaluate("()=>{window.SNOWMAN_LOGIN=1;window.SNOWMAN_USER={id:123}}")
                with pytest.raises(RuntimeError,match="未提供明确"):
                    await src.require_login()
            finally:
                await edge.close()

    asyncio.run(exercise())
