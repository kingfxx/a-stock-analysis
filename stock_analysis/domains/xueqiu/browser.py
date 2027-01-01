"""Persistent login profile. All page traffic is denied unless explicitly brokered."""
import asyncio
import base64
import re
from threading import Thread
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, parse_qs

import requests

from stock_analysis.collection.collection import RequestCollector, SourceRequestFailed, parsed_source


class LoginRequired(RuntimeError):
    pass


CHROMIUM_MODE = 'INVESTMENT_XUEQIU_CHROMIUM_MODE'


def chromium_options(home):
    """Shared options for sync and async persistent browser contexts."""
    options = dict(executable_path=executable(), headless=True, chromium_sandbox=True,
                   service_workers='block', accept_downloads=False)
    if os.environ.get('INVESTMENT_MODE') == 'nas':
        mode = os.environ.get(CHROMIUM_MODE, 'sandbox')
        if mode not in ('sandbox', 'compat'):
            raise ValueError('雪球 Chromium 模式无效')
        options['chromium_sandbox'] = mode == 'sandbox'
        options['env'] = {key: os.environ[key] for key in ('PATH', 'LANG', 'TZ') if key in os.environ}
        options['env'].update(HOME=home, TMPDIR=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home,
                              XDG_DATA_HOME=home, XDG_RUNTIME_DIR=home)
    return options


def probe_chromium():
    """Boot the image's actual browser offline with an empty, disposable profile."""
    from playwright.sync_api import sync_playwright

    with TemporaryDirectory(prefix='xueqiu-probe-') as home, sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(Path(home) / 'profile'), **chromium_options(home), offline=True, timeout=15000)
        try:
            page = context.new_page()
            page.goto('data:text/html,<title>chromium-ready</title>')
            if page.title() != 'chromium-ready':
                raise RuntimeError('Chromium 未通过离线页面检查')
        finally:
            context.close()


def profile():
    if os.environ.get("INVESTMENT_MODE") == "nas":
        return Path("/var/lib/investment-xueqiu/profile")
    root = Path.home()/".investment-xueqiu"
    link = root/"profile-path.txt"
    if os.getenv("INVESTMENT_XUEQIU_PROFILE"):
        return Path(os.environ["INVESTMENT_XUEQIU_PROFILE"])
    if os.name == "nt" and link.is_file():
        target = Path(link.read_text(encoding="utf-8-sig").strip())
        if target.is_absolute() and target.name == ".xueqiu_browser_profile" and not target.drive.startswith("\\"):
            return target
    return root/"profile"


def executable():
    if os.name != "nt":
        return "/usr/bin/chromium"
    for folder in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        path = Path(os.getenv(folder, ".")) / "Google/Chrome/Application/chrome.exe"
        if path.is_file():
            return str(path)
    return None



def desktop_user_agent(native):
    """Keep the installed browser's actual platform and version."""
    return native.replace("HeadlessChrome/", "Chrome/")


def allowed(url, kind):
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc not in ('www.xueqiu.com','xueqiu.com','xqimg.imedao.com',
                                                'assets.imedao.com','stock.xueqiu.com'):
        return False
    if kind == 'Document':
        return u.netloc in ('www.xueqiu.com','xueqiu.com') and bool(re.fullmatch(r'/|/S/(SH|SZ)[0-9]{6}',u.path))
    if kind == 'Script':
        return u.path.endswith('.js')
    if kind not in ('XHR','Fetch'):
        return False
    return ((u.netloc=='stock.xueqiu.com' and u.path=='/v5/stock/hot_stock/list.json')
            or (u.netloc in ('www.xueqiu.com','xueqiu.com') and u.path=='/query/v1/symbol/search/status.json'))


def challenge(text):
    return bool(re.search(r'<title[^>]*>[^<]*(验证码|访问验证|安全验证|captcha|access denied)|访问过于频繁|访问频率过高',text,re.I))


def classify_error(response):
    """Inspect only the error envelope. Never retain its text or request identifiers."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        message = " ".join(str(body.get(k, "")) for k in ("error_description","error_msg","message","msg","error"))
        code = str(body.get("error_code", ""))
        if re.fullmatch(r"[0-9]{1,8}", code):
            response.source_error_code = code
    else:
        message = response.text[:10000]
    response.login_required = bool(re.search(
        r"重新登录|请登录|未登录|登录.{0,6}(失效|过期)|login required|invalid_token|token.{0,10}expired", message, re.I))
    response.challenge = bool(response.challenge or response.headers.get("Retry-After") or re.search(
        r"验证码|访问验证|安全验证|访问.{0,5}(受限|频繁)|请求.{0,5}频繁|操作频繁|captcha|access denied|too many requests", message, re.I))
    response._content = b""


class Browser:
    """Browser events stay on one loop. A single background collector sends one paused request."""
    def __init__(self, db, path, cancelled):
        self.path = path
        self.http = RequestCollector(db,session=self,cancelled=lambda: self.closing or cancelled())
        self.loop = asyncio.new_event_loop()
        self.thread = Thread(target=self.loop.run_forever,daemon=True)
        self.account_only = False
        self.failure = None
        self.batch = None
        self.observed = []
        self.resources = []
        self.active = True
        self.seen_paths=set()
        self.pending = {}
        self.script_headers = None
        self.discussion_url=None
        self.closing = False

    def call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro,self.loop).result()

    def __enter__(self):
        self.thread.start()
        try:
            self.call(self.open())
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self,*args):
        self.closing = True
        try:
            self.call(self.shutdown())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()

    async def shutdown(self):
        for future in self.pending.values():
            if not future.done():
                future.set_exception(ConnectionError())
        try:
            if hasattr(self,'ctx'):
                await self.ctx.close()
        finally:
            try:
                if hasattr(self,'pw'):
                    await self.pw.stop()
                await self.loop.shutdown_default_executor()
            finally:
                if hasattr(self, 'browser_home'):
                    self.browser_home.cleanup()

    async def open(self):
        from playwright.async_api import async_playwright
        if not self.path.is_dir():
            raise LoginRequired("请先登录雪球专用浏览器")
        self.pw = await async_playwright().start()
        self.lock = asyncio.Lock()
        home = None
        if os.environ.get("INVESTMENT_MODE") == "nas":
            root=self.path.parent
            if not any(line.split()[4]==str(root) for line in Path("/proc/self/mountinfo").read_text().splitlines()) or root.stat().st_mode & 0o077 or root.stat().st_uid!=os.getuid():
                raise ValueError("雪球挂载、属主或权限异常")
            self.browser_home = TemporaryDirectory(prefix='xueqiu-browser-')
            home = self.browser_home.name
        self.ctx = await self.pw.chromium.launch_persistent_context(str(self.path), **chromium_options(home),
            args=['--disable-background-networking','--disable-extensions','--disk-cache-size=1'])
        self.page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
        if not {'xq_a_token','u'} <= {c['name'] for c in await self.ctx.cookies('https://www.xueqiu.com')}:
            raise LoginRequired("请重新登录雪球专用浏览器")
        # A separate page or worker must not escape this page's CDP budget.
        await self.ctx.add_init_script("window.open=()=>null; window.Worker=undefined; window.SharedWorker=undefined;")
        await self.ctx.route_web_socket("**/*",lambda ws:ws.close())
        self.cdp = await self.ctx.new_cdp_session(self.page)
        ua = await self.page.evaluate('navigator.userAgent')
        await self.cdp.send('Network.setUserAgentOverride',dict(userAgent=desktop_user_agent(ua)))
        await self.cdp.send('Network.setCacheDisabled',dict(cacheDisabled=True))
        await self.cdp.send('Network.clearBrowserCache')
        await self.cdp.send('Network.setBypassServiceWorker',dict(bypass=True))
        self.cdp.on('Fetch.requestPaused',self.paused)
        await self.cdp.send('Fetch.enable',dict(patterns=[dict(urlPattern='*',requestStage='Request')]))

    async def exchange(self, rid):
        future = self.loop.create_future()
        self.pending[rid] = future
        try:
            options = dict(requestId=rid,interceptResponse=True)
            if self.script_headers is not None:
                options['headers'] = self.script_headers
            await self.cdp.send('Fetch.continueRequest',options)
            event = await asyncio.wait_for(future,45)
            r = requests.Response()
            r.status_code = event['responseStatusCode']
            r.headers.update({h['name']:h['value'] for h in event.get('responseHeaders',[])
                              if h['name'].lower() in ('content-type','retry-after')})
            r.encoding='utf-8'
            r._content=b''
            if r.status_code==200 or (r.status_code>=400 and self.kind in ('XHR','Fetch')):
                try:
                    data=await self.cdp.send('Fetch.getResponseBody',dict(requestId=rid))
                    r._content=base64.b64decode(data['body']) if data['base64Encoded'] else data['body'].encode()
                except Exception:
                    if r.status_code==200:
                        raise
            sample=r.text[:100000]
            r.challenge=challenge(sample) if self.kind!='Script' or sample.lstrip().startswith('<') else False
            if r.status_code==200 and self.kind in ('XHR','Fetch') and sample.lstrip().startswith('<'):
                r.challenge=True
            if r.status_code>=400 and self.kind in ('XHR','Fetch'):
                classify_error(r)
            return r
        finally:
            del self.pending[rid]

    def get(self,url,**kwargs):
        try:
            return self.call(self.exchange(self.rid))
        except Exception:
            raise requests.ConnectionError() from None

    async def paused(self,event):
        rid=event['requestId']
        if rid in self.pending:
            future=self.pending[rid]
            if not future.done():
                future.set_result(event)
            return
        if self.closing:
            return
        req=event['request']
        kind=event['resourceType']
        url=req['url']
        parts=urlsplit(url)
        async def abort():
            if not self.closing and not self.page.is_closed():
                await self.cdp.send('Fetch.failRequest',dict(requestId=rid,errorReason='Aborted'))
        if kind=='Document' and re.search(r'/captcha|/verify|/challenge',parts.path):
            try:
                await asyncio.to_thread(self.http.block,'xueqiu',self.http.state('xueqiu'),'网页验证')
            except Exception as exc:
                self.failure=exc
        if kind=='Document' and re.search(r'/login|/passport',parts.path):
            self.failure=LoginRequired("页面要求重新登录")
        if self.account_only and (kind != 'Document' or parts.path != '/'):
            await abort()
            return
        if not self.active or not self.batch or req['method']!='GET' or not allowed(url,kind):
            await abort()
            return
        owner=self.batch
        async with self.lock:
            if self.failure or self.closing or owner!=self.batch or not self.active:
                await abort()
                return
            if kind=='Document' and url in self.seen_paths:
                self.failure=SourceRequestFailed("重复跳转")
                await abort()
                return
            if kind=='Document':
                self.seen_paths.add(url)
            self.rid,self.kind=rid,kind
            request_headers = req.get('headers', {})
            conditional = ('if-none-match', 'if-modified-since')
            # A 304 has no script body for this cache-disabled browser.
            self.script_headers = None
            if kind == 'Script' and any(name.lower() in conditional for name in request_headers):
                self.script_headers = [dict(name=name,value=value) for name,value in request_headers.items()
                                       if name.lower() not in conditional]
            params={k:v[0] for k,v in parse_qs(parts.query).items()
                    if k in ('page','count','source','sort','symbol','type','size','market','period') and re.fullmatch(r'[0-9]{1,6}|user|time|all|(?:SH|SZ)[0-9]{6}',v[0])}
            path=parts.path if kind!='Script' else '/script'
            try:
                r,sid=await asyncio.to_thread(self.http.get,self.batch,'xueqiu','xueqiu.'+kind,
                    'https://'+parts.netloc+path,params,expect='html' if kind in ('Document','Script') else 'json',
                    evidence_mode='metadata_only',healthy_response=lambda r: r.status_code==200 and
                        kind=='Document' and '雪球' in r.text and (
                            'SNB.user' in r.text or (self.account_only and 'SNOWMAN_LOGIN' in r.text
                                                     and 'SNOWMAN_USER' in r.text)))
                self.resources.append((kind,parts.netloc,path,r.status_code))
                if self.closing:
                    parsed_source(self.http.db,sid,error='已停止')
                    return
                if r.status_code in (301,302,303,307,308):
                    parsed_source(self.http.db,sid,fields=['redirect'])
                elif kind=='Script' and r.status_code==304:
                    parsed_source(self.http.db,sid,fields=['not_modified'])
                elif r.status_code!=200:
                    parsed_source(self.http.db,sid,error='非预期 HTTP 状态')
                    raise SourceRequestFailed(f"非预期 HTTP {r.status_code}")
                elif kind in ('XHR','Fetch'):
                    try:
                        payload=r.json()
                    except ValueError:
                        parsed_source(self.http.db,sid,error='非JSON响应')
                        raise SourceRequestFailed("非JSON响应") from None
                    if path=='/query/v1/symbol/search/status.json':
                        if params.get('source')=='user':
                            self.discussion_url=url
                        if params.get('source')=='all':
                            parsed_source(self.http.db,sid,fields=['excluded_all'])
                    self.observed.append((path,params,payload,sid))
                else:
                    parsed_source(self.http.db,sid,fields=[kind])
                    if kind=='Document':
                        self.document_sid=sid
                await self.cdp.send('Fetch.continueResponse',dict(requestId=rid))
            except Exception as exc:
                if self.failure is None or isinstance(self.failure, SourceRequestFailed):
                    self.failure=exc
                await abort()

    async def navigate(self,batch,path):
        # Drain the previous page before rotating its batch and response buffer.
        async with self.lock:
            if self.failure is not None:
                if self.batch == batch or not isinstance(self.failure, SourceRequestFailed):
                    raise self.failure
                self.failure = None
            self.seen_paths.clear()
            self.batch=batch
            self.active=True
            self.discussion_url=None
            self.observed.clear()
        try:
            await self.page.goto('https://www.xueqiu.com'+path,wait_until='domcontentloaded',timeout=600000)
        except Exception:
            if self.failure:
                raise self.failure
            raise RuntimeError("雪球页面加载失败或跳转目标不在许可范围") from None
        if self.failure:
            raise self.failure
