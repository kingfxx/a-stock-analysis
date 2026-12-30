"""Temporary Linux worker. Protocol is private stdin/stdout. Never log page or input."""
import base64
import ipaddress
import json
import os
import re
import select
import socket
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit

from stock_analysis.collection.collection import begin_batch, finish_batch, LoginExpired, ProviderBlocked, RequestCollector
from stock_analysis.infrastructure.runtime_settings import require_collection
from stock_analysis.infrastructure.storage import Database
from . import profile_guard as guard
from .browser import Browser, LoginRequired, executable, challenge, desktop_user_agent
from .login_landing import open_landing
from .source import Source

SITES = {"www.xueqiu.com", "xueqiu.com"}
HOSTS = SITES | {"assets.imedao.com", "xqimg.imedao.com"}
WIDTH, HEIGHT = 1440, 810


def permitted(url, method, kind):
    u = urlsplit(url)
    if u.scheme != "https" or u.netloc not in HOSTS or "%" in u.path or ".." in u.path:
        return False
    if (u.netloc == "www.xueqiu.com" and kind == "XHR" and (method, u.path) in {
            ("POST", "/snb/provider/generate-qr-code"), ("GET", "/snb/provider/query-qr-code-state"),
            ("GET", "/snb/provider/public_key"), ("GET", "/snb/provider/gee_test/get"),
            ("POST", "/snb/provider/login"), ("GET", "/account/login/qrcode/query")}):
        return True
    if kind == "Document":
        return method == "GET" and u.netloc in SITES and u.path in ("/", "/login", "/account/login")
    if kind in ("XHR", "Fetch", "Image") and u.netloc in SITES:
        if method in ("GET","POST") and re.fullmatch(
            r"/(?:uc_passport/account/login/qrcode|service/(?:auth|login|captcha|sms|qrcode)|account/(?:login|captcha|verify|sms|qrcode)|"
            r"login|captcha|passport/login|oauth2/access_token)(?:[./][A-Za-z0-9_./-]*)?", u.path):
            return True
    return (method == "GET" and kind in ("Script","Stylesheet","Image","Font")
            and u.path.lower().endswith((".js",".css",".png",".jpg",".svg",".woff",".woff2",".webp",".gif")))


def resolver():
    rules = []
    for host in sorted(HOSTS):
        addresses = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(r[4][0]).is_global for r in addresses):
            raise ValueError("非公网地址")
        rules.append(f"MAP {host} {addresses[0][4][0]}")
    return "--host-resolver-rules=" + ", ".join(rules + ["MAP * ~NOTFOUND"])


def verify(db):
    print(json.dumps(dict(verifying=True)), flush=True)
    batch = begin_batch(db, None, "xueqiu.account", "xueqiu", domain="xueqiu",
                        scope={"evidence_mode":"metadata_only"})
    try:
        with Browser(db, guard.ROOT/"profile", lambda: False) as br:
            br.account_only = True
            br.call(br.navigate(batch, "/"))
            br.call(Source(br, None).require_login())
    except BaseException:
        finish_batch(db, batch, "failed", error="账户验证未完成")
        raise
    finish_batch(db, batch, "complete")
    guard.record("valid", True)
    return "已登录"


def input_event(page, event, clip=None):
    kind = event["kind"]
    if kind in ("down", "up", "move"):
        x, y = event["x"], event["y"]
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise ValueError
        if clip:
            if x >= clip["width"] or y >= clip["height"]:
                raise ValueError
            x += clip["x"]
            y += clip["y"]
        page.mouse.move(x, y)
        if kind == "down":
            page.mouse.down()
        if kind == "up":
            page.mouse.up()
    elif kind == "key":
        key = event["key"]
        if key in ("Backspace","Enter","Tab","Delete","ArrowLeft","ArrowRight"):
            page.keyboard.press(key)
        elif len(key) == 1 and key.isprintable():
            page.keyboard.insert_text(key)
        else:
            raise ValueError
    else:
        raise ValueError


def interact(ctx, db):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(10000)
    ctx.on("page", lambda popup: popup.close())
    ctx.route_web_socket("**/*", lambda ws: ws.close())
    ctx.add_init_script("""window.open=()=>null;window.Worker=window.SharedWorker=window.RTCPeerConnection=undefined;
        document.addEventListener('click',e=>{if(e.target.matches('input[type=file]'))e.preventDefault()},true)""")
    page.on("filechooser", lambda chooser: chooser.set_files([]))
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.on("download", lambda download: download.cancel())
    # Context routing covers new pages too. CDP checks every redirect and response before delivery.
    notices = set()
    polling = False

    def observe(response):
        nonlocal polling
        path = urlsplit(response.url).path
        if path == "/snb/provider/query-qr-code-state" and response.status == 200:
            polling = True
        if path.startswith(("/snb/provider/", "/uc_passport/")) and response.status >= 400:
            notices.add(f"认证请求 HTTP {response.status}，请暂停操作")
    page.on("response", observe)

    def restrict(route):
        request = route.request
        if (request.frame == page.main_frame and permitted(request.url, request.method,
                {"xhr":"XHR"}.get(request.resource_type, request.resource_type.title()))):
            route.continue_()
        else:
            parts = urlsplit(request.url)
            if parts.netloc in SITES and parts.path.startswith(("/uc_passport/", "/snb/provider/", "/account/login")):
                notices.add("认证请求被本地规则阻止，请勿重复提交")
            elif parts.hostname and parts.hostname.endswith((".geetest.com", ".geevisit.com")):
                notices.add("官方验证码组件暂不可用，请改用扫码")
            route.abort()
    ctx.route("**/*", restrict)
    cdp = ctx.new_cdp_session(page)
    ua = desktop_user_agent(page.evaluate("navigator.userAgent"))
    cdp.send("Network.setUserAgentOverride", {"userAgent":ua})
    blocked = []
    def paused(event):
        req = event["request"]
        status = event.get("responseStatusCode")
        retry = next((h["value"] for h in event.get("responseHeaders", [])
                      if h["name"].lower()=="retry-after"), None)
        if status in (403, 429, 567) or retry or re.search(r"/(?:challenge|verify_access)(?:/|$)",urlsplit(req["url"]).path):
            if not blocked:
                reason = f"网页登录 HTTP {status}" if status in (403,429,567) else (
                    "网页登录 Retry-After" if retry else "网页访问验证")
                blocked.append((reason, retry, status))
        allow = not blocked and permitted(req["url"], req["method"], event["resourceType"])
        params = {"requestId":event["requestId"]}
        if not allow:
            params["errorReason"] = "Aborted"
        cdp.send("Fetch.continueRequest" if allow else "Fetch.failRequest", params)
    cdp.on("Fetch.requestPaused", paused)
    cdp.send("Fetch.enable", {"patterns":[{"urlPattern":"*", "requestStage":s} for s in ("Request","Response")]})
    try:
        open_landing(page, db, blocked)
        qr = page.get_by_text("二维码登录", exact=True).first
        try:
            qr.click(timeout=3000)
        except Exception:
            pass
        clip = None
        while not blocked:
            if challenge("<title>"+page.title()+"</title>"):
                blocked.append(("网页访问验证", None, None))
                break
            if page.evaluate("()=>Boolean(window.SNB?.user?.id>0 || window.SNB?.isLogin===true)"):
                return True
            # Center the visible official card, keeping the QR at native resolution.
            box = qr.bounding_box(timeout=500) if qr.is_visible() else None
            clip = None
            if box and not notices:
                clip = dict(x=max(0, min(WIDTH-520, int(box["x"])-346)),
                            y=max(0, min(HEIGHT-540, int(box["y"])-90)), width=520, height=540)
            frame = page.screenshot(type="png" if clip else "jpeg", clip=clip, timeout=5000)
            if blocked:
                break
            notice = "；".join(sorted(notices)) if notices else ("正在等待雪球 App 确认" if polling and clip else "")
            print(json.dumps(dict(frame=base64.b64encode(frame).decode(), card=bool(clip), notice=notice)), flush=True)
            while not select.select([sys.stdin], [], [], .1)[0]:
                page.wait_for_timeout(80)
                if blocked:
                    return False
            line = sys.stdin.readline()
            if not line:
                return False
            cmd = json.loads(line)
            if cmd["action"] == "finish":
                return True
            if cmd["action"] == "input":
                for event in cmd["events"][:64]:
                    input_event(page, event, clip)
    finally:
        if blocked:
            http = RequestCollector(db)
            reason, retry, _ = blocked[0]
            http.block("xueqiu", http.state("xueqiu"), reason, SimpleNamespace(headers={"Retry-After":retry}))


def run(db, action):
    from playwright.sync_api import sync_playwright
    require_collection()
    guard.check_mount()
    if action == "check":
        return verify(db)
    if action not in ("start", "logout"):
        raise ValueError
    if action == "start":
        guard.record("pending")
    folder = guard.ROOT/"profile"
    folder.mkdir(mode=0o700, exist_ok=True)
    offline = action == "logout"
    args = ["--disable-background-networking","--disable-extensions","--disable-quic","--no-proxy-server",
            "--disk-cache-size=1", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--host-resolver-rules=MAP * ~NOTFOUND" if offline else resolver()]
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(folder), executable_path=executable(),
            chromium_sandbox=True, headless=True, accept_downloads=False, service_workers="block",
            viewport=dict(width=WIDTH,height=HEIGHT), args=args, offline=offline)
        try:
            if offline:
                ctx.clear_cookies()
                session = ctx.new_cdp_session(ctx.pages[0])
                for site in SITES:
                    session.send("Storage.clearDataForOrigin", {"origin":"https://"+site,"storageTypes":"all"})
                if ctx.cookies():
                    raise RuntimeError
            elif not interact(ctx, db):
                return "已取消"
        finally:
            ctx.close()
    if offline:
        guard.record("logout")
        return "已清除 NAS 专用浏览器登录状态，未注销远端会话"
    return verify(db)


def main():
    os.umask(0o077)
    db = Database(sys.argv[1])
    if not sys.stdin.readline():
        return
    try:
        message = run(db, sys.argv[2])
    except (LoginRequired, LoginExpired):
        guard.record("expired", True)
        message = "请人工重新登录雪球"
    except ProviderBlocked:
        message = "来源拒绝或冷却中"
    except Exception:
        if guard.state().get("status") not in ("expired","logout"):
            guard.record("unknown")
        message = "暂时无法验证，请检查网络、浏览器及页面兼容性"
    print(json.dumps(dict(done=True, message=message)), flush=True)


if __name__ == "__main__":
    main()
