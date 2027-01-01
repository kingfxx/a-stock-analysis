"""Use the actual page and its data requests. Never issue a guest fallback."""
import asyncio

from stock_analysis.collection.collection import SourceRequestFailed, parsed_source
from .parser import discussion, ranking


class Source:
    def __init__(self, browser, secret):
        self.browser = browser
        self.http = browser.http
        self.secret = secret
        self.sentiment_enabled = False
        self.sentiment_inputs = {}

    def ranking(self, batch):
        return self.browser.call(self.board(batch))

    async def board(self, batch):
        br = self.browser
        await br.navigate(batch, "/")
        await self.require_login()
        panel = br.page.locator(".stock-hot__container").first
        try:
            for label in ("沪深","24小时内最热"):
                await self.select_board(panel,label)
            if br.failure:
                raise br.failure
            rows = await panel.evaluate(r"""el=>{
                const selected = Array.from(el.querySelectorAll('a.active')).map(a=>a.textContent.trim());
                if(!selected.includes('沪深')||!selected.includes('24小时内最热'))return [];
                return Array.from(el.querySelectorAll('.stock-name a[href*="/S/"]')).map(a=>{
                    let node=a.parentElement;
                    while(node && node!==el && node.querySelectorAll('.stock-name a').length<=1) {
                        const match=node.innerText.trim().match(/^(\d+)\s+/);
                        if(match)return [Number(match[1]),a.pathname.slice(3),a.textContent.trim()];
                        node=node.parentElement;
                    }
                    return [0,a.pathname.slice(3),a.textContent.trim()];
                });
            }""")
            names = ranking("沪深","24小时内最热",rows)
            path,params,payload,sid=br.observed[-1]
            items=payload["data"]["items"]
            if (path!="/v5/stock/hot_stock/list.json" or params.get("type")!="22"
                    or payload.get("error_code") not in (None,0,"0")
                    or not isinstance(items,list) or len(items)!=len(names)
                    or any(ticker not in row.values() for ticker,row in zip(names,items))):
                raise ValueError("榜单与响应不一致")
            parsed_source(self.http.db,sid,fields=["ranking"])
            return names,sid
        except Exception:
            if br.failure:
                raise br.failure
            for _,_,_,sid in br.observed:
                parsed_source(self.http.db,sid,error="所选榜单校验失败")
            raise ValueError("榜单未通过校验") from None
        finally:
            br.active=False

    async def select_board(self,panel,label):
        br=self.browser
        for i in range(1500):
            if br.failure:
                raise br.failure
            if i%10==0:
                await asyncio.to_thread(self.http.check_cancelled)
            if br.observed and not br.lock.locked() and await panel.count():
                selected=await panel.evaluate("""(el,label)=>{
                    const a=Array.from(el.querySelectorAll('a')).find(x=>x.textContent.trim()===label);
                    if(!a)return null;
                    if(a.classList.contains('active'))return 'selected';
                    a.click();return 'loading';
                }""",label)
                if selected=="selected":
                    return
                if selected=="loading":
                    for _,_,_,sid in br.observed:
                        parsed_source(self.http.db,sid,fields=["intermediate_board"])
                    br.observed.clear()
            await asyncio.sleep(.2)
        raise ValueError("热榜切换超时")

    def page(self, batch, ticker, page):
        return self.browser.call(self.read_page(batch,ticker,page))

    async def wait_for_list(self, source, ticker, page, count=None):
        br=self.browser
        for _ in range(1200):
            if br.failure:
                raise br.failure
            for path,params,payload,sid in br.observed:
                if (path=='/query/v1/symbol/search/status.json' and params.get('source')==source
                        and params.get('symbol')==ticker and params.get('page')==str(page)
                        and params.get('sort')=='time' and (not count or params.get('count')==str(count))):
                    return params,payload,sid
            if _%10==0:
                await asyncio.to_thread(self.http.check_cancelled)
            await asyncio.sleep(.25)
        label = "雪球首屏列表" if source == "all" else "雪球目标讨论页"
        raise SourceRequestFailed(f"未收到{label}响应")

    async def read_page(self, batch, ticker, page):
        br=self.browser
        if page==1:
            await br.navigate(batch,"/S/"+ticker)
            await self.wait_for_list("all",ticker,1)
            await self.require_login()
            await br.page.locator(".stock-timeline-tabs a").filter(has_text="讨论").first.click(timeout=15000)
            params,payload,sid=await self.wait_for_list("user",ticker,1)
            if params.get("count")!="20":
                parsed_source(self.http.db,sid,fields=["discussion_identity"])
        if page>1 or params.get("count")!="20":
            if not br.discussion_url:
                raise ValueError("无已验证讨论入口")
            br.observed.clear()
            await br.page.evaluate("""([url,n])=>{
              const u=new URL(url);
              if(u.origin!==location.origin || u.pathname!=='/query/v1/symbol/search/status.json')throw Error();
              u.searchParams.set('count','20');
              u.searchParams.set('page',String(n));
              fetch(u,{credentials:'same-origin',redirect:'error'}).catch(()=>{});
            }""",[br.discussion_url,page])
            params,payload,sid=await self.wait_for_list("user",ticker,page,20)
        try:
            result=discussion(payload,ticker,page,self.secret)
        except Exception:
            parsed_source(self.http.db,sid,error="讨论结构异常")
            raise ValueError("讨论结构异常") from None
        parsed_source(self.http.db,sid,fields=["post_id","created_ms","kind","author","author_user_id","author_screen_name"])
        if self.sentiment_enabled:
            from .sentiment_parser import sentiment_input
            self.sentiment_inputs = {row["id"]: sentiment_input(row, ticker) for row in payload["list"]}
        return result,sid

    async def require_login(self):
        if getattr(self.browser, "account_only", False):
            # Only return a verdict from the official homepage. No account data crosses the boundary.
            verdict = await self.browser.page.evaluate("""()=>{
                const flag=window.SNOWMAN_LOGIN, id=window.SNOWMAN_USER?.id;
                if(location.protocol!=='https:' || !['www.xueqiu.com','xueqiu.com'].includes(location.host)
                    || location.pathname!=='/')return 'unknown';
                if(flag===1 && Number.isSafeInteger(id) && id>0)return 'valid';
                if(flag===0 && !id)return 'expired';
                return 'unknown';
            }""")
            if verdict == "expired":
                from .browser import LoginRequired
                raise LoginRequired("登录已失效，请人工重新登录")
            if verdict != "valid":
                raise RuntimeError("首页未提供明确的登录证明")
            self.browser.verified = True
            return
        valid=await self.browser.page.evaluate("""()=>Boolean(
            window.SNB?.user?.id>0 || window.SNB?.isLogin===true ||
            document.querySelector('a[href*="/logout"]') ||
            (document.body.innerText.includes('退出') && document.querySelector('a[href*="/u/"] img')))""")
        if not valid:
            if await self.browser.page.evaluate("()=>window.SNB?.isLogin===false"):
                from .browser import LoginRequired
                raise LoginRequired("登录已失效，请人工重新登录")
            raise RuntimeError("未确认账户登录，请人工核实")
        self.browser.verified = True
