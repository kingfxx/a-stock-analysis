import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from plotly.offline import get_plotlyjs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_analysis.http import rendering
from stock_analysis.http.assets import ASSET_PATHS, asset_path

HOST = "https://investment.test"
PAGES = {"/": "index.html", "/indices": "indices.html", "/portfolio": "portfolio.html",
         "/nas/login": "nas-login.html", "/nas/account": "nas-account.html"}
THEME = "research-theme"
MOBILE = "Mozilla/5.0 (Linux; Android 17; Mobile) AppleWebKit/537.36 Chrome/149.0.0.0 Mobile Safari/537.36"


def serve(route, templates=None):
    url = urlsplit(route.request.url)
    if url.hostname != "investment.test":
        route.abort()
        return
    path = url.path
    name = PAGES.get(path)
    if path == "/" and "tab=shipping-forecast" in url.query:
        name = "shipping-forecast.html"
    if path == "/" and "tab=aluminum-forecast" in url.query:
        name = "aluminum-forecast.html"
    assert route.request.method == "GET", route.request.url
    if name:
        section = {"/indices": "indices", "/portfolio": "portfolio"}.get(path, "stock")
        template = templates[name] if templates else Path("web/pages", name).read_text(encoding="utf-8")
        body = template.replace(
            "__RESEARCH_SIDEBAR__", rendering.research_sidebar(section, nas_account=True)
        ).replace("__CODE__", "601919").replace("__ERROR__", "").replace(
            "__PAYLOAD__", '{"code":"601919","name":"中远海控","collection":{}}'
        ).replace("__MESSAGE__", "").replace("__COMPANY_CODE__", "601600").replace(
            "__COMPANY_NAME__", "中国铝业"
        )
        route.fulfill(content_type="text/html; charset=utf-8", body=rendering.mobile_page(body))
    elif path == "/plotly.min.js":
        route.fulfill(content_type="text/javascript", body=get_plotlyjs())
    elif path[1:] in ASSET_PATHS:
        route.fulfill(path=asset_path(path[1:]), content_type={
            ".js":"text/javascript", ".css":"text/css"
        }.get(Path(path).suffix))
    else:
        route.fulfill(status=404, json={"error": "离线测试样本"})


def desktop(browser, *, live_host=None, templates=None, screenshots=None):
    snapshots = {}
    host = live_host or HOST
    pages = ("/", "/indices", "/portfolio") if live_host else PAGES
    for width, height in [(390, 844), (799, 768), (800, 768), (801, 768), (1100, 768),
                          (1101, 768), (1366, 768), (1920, 1080)]:
        for theme in (["light", "dark"] if width >= 1366 else ["dark"]):
            context = browser.new_context(viewport={"width": width, "height": height},
                                          has_touch=width == 390, color_scheme=theme)
            context.add_init_script(f"localStorage.setItem({THEME!r}, {theme!r})")
            page = context.new_page()
            if live_host:
                page.route("**/*", lambda route: live_guard(route))
            else:
                page.route("**/*", lambda route: serve(route, templates))
            for path in pages:
                requests = []
                errors = []
                request_listener = lambda request: requests.append(request.method + " " + urlsplit(request.url).path)
                error_listener = lambda error: errors.append(str(error))
                page.on("request", request_listener)
                page.on("pageerror", error_listener)
                response = page.goto(host + path, wait_until="load" if live_host else "networkidle")
                assert response.status == 200
                if not live_host:
                    page.evaluate("document.fonts.ready")
                assert not page.locator("html[data-mobile-layout], .mobile-nav").count()
                assert not any("/mobile" in request for request in requests)
                state = page.evaluate("""() => ({
                  viewport: innerWidth, width: document.documentElement.scrollWidth,
                  elements: [...document.querySelectorAll('main, .stock-sidebar, .research-tabs, #cached-picker')].map(e => {
                    const {x,y,width,height} = e.getBoundingClientRect();
                    return [x,y,width,height,getComputedStyle(e).color,getComputedStyle(e).display];
                  }),
                  nav: [...document.querySelectorAll('.research-tabs a,.research-tabs button')].map(e => e.textContent)
                })""")
                shot_path = None
                if screenshots:
                    name = path.strip("/").replace("/", "-") or "stock"
                    shot_path = screenshots / f"{width}x{height}-{theme}-{name}.png"
                view = page.screenshot(path=shot_path, animations="disabled", caret="hide")
                state["image"] = hashlib.sha256(view).hexdigest()
                state["api"] = sorted(r for r in requests if "/api/" in r)
                state["errors"] = errors
                snapshots[f"{width}x{height}/{theme}{path}"] = state
                page.remove_listener("request", request_listener)
                page.remove_listener("pageerror", error_listener)
            context.close()
    return snapshots


def compare(expected, actual, ignore_image=False):
    assert expected.keys() == actual.keys()
    differences = {key: [field for field in actual[key] if actual[key][field] != expected[key][field]]
                   for key in actual if actual[key] != expected[key]}
    if ignore_image:
        assert all(fields == ["image"] for fields in differences.values()), differences
        print(f"{len(differences)} screenshot hash differences, layout, requests and script errors consistent")
    else:
        assert not differences, differences


def live_guard(route, *, market_reads=False):
    request = route.request
    url = urlsplit(request.url)
    if request.method != "GET" or url.hostname != "127.0.0.1":
        route.abort()
    elif url.path.startswith("/api/") and not (market_reads and url.path in {
        "/api/stock-panels", "/api/statements", "/api/business-segments",
        "/api/indices/catalog", "/api/indices/chart", "/api/indices/status",
    }):
        # Keep live HTML and resources. No API can initialize or refresh real data.
        route.fulfill(status=404, json={"error": "隔离验证"})
    else:
        route.continue_()


def mobile(browser, screenshots):
    checks = []
    for width, height in [(360, 780), (390, 844), (412, 892), (430, 932), (850, 393)]:
        for theme in ("light", "dark"):
            app = theme == "dark"
            agent = MOBILE + (" InvestmentResearchAndroid/1" if app else "")
            context = browser.new_context(viewport={"width": width, "height": height},
                                          is_mobile=True, has_touch=True,
                                          user_agent=agent, color_scheme=theme)
            context.add_init_script(f"""
                localStorage.setItem({THEME!r}, {theme!r});
                Object.defineProperty(navigator, 'userAgentData', {{value: {{mobile: {str(not app).lower()}}}}});
            """)
            page = context.new_page()
            page.route("**/*", lambda route: serve(route))
            mobile_marker = 'app' if app else 'browser'
            for path in ("/", "/portfolio", "/indices", "/?tab=shipping-forecast",
                         "/?tab=aluminum-forecast&code=601600", "/nas/login", "/nas/account"):
                print(f"mobile {width}x{height} {theme} {path}", flush=True)
                page.goto(HOST + path, wait_until="domcontentloaded")
                if path.startswith("/nas/"):
                    assert page.locator("main form button").is_visible()
                else:
                    page.locator(f'html[data-mobile-layout="{mobile_marker}"]').wait_for()
                overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                assert overflow <= 1, (width, height, theme, path, overflow)
                if path in ("/", "/portfolio", "/indices"):
                    assert page.locator(".stock-sidebar > .research-tabs").is_hidden()
                    assert page.locator(".mobile-nav").is_hidden()
                    page.locator(".mobile-nav-handle").tap()
                    page.get_by_role("button", name="更多", exact=True).tap()
                    drawer = page.locator(".mobile-drawer")
                    assert drawer.is_visible()
                    assert drawer.get_by_text("NAS 会话").is_visible()
                    if path == "/":
                        assert page.locator("#valuation-price-overlay").get_attribute("aria-pressed") == "true"
                        assert page.locator("#valuation-notes-toggle").get_attribute("aria-pressed") == "false"
                        drawer.get_by_role("button", name="财务分析").tap()
                        assert page.locator("#statements-tab").get_attribute("aria-selected") == "true"
                        assert drawer.is_hidden()
                        for label in ("行业内对比", "投资笔记", "主营构成", "后台维护", "企业经营趋势"):
                            page.locator(".mobile-nav-handle").tap()
                            page.get_by_role("button", name="更多", exact=True).tap()
                            drawer.get_by_role("button", name=label).tap()
                            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1, (width, theme, label)
                    else:
                        assert page.evaluate("window.closeInvestmentMobileOverlay()")
                        assert drawer.is_hidden()
                    if path != "/portfolio":
                        page.locator("#stock-picker-summary").tap()
                        page.locator("#cached-search").wait_for()
                        assert page.evaluate("""() => {
                          const menu = document.querySelector('.cached-menu');
                          const r = menu.getBoundingClientRect();
                          return document.activeElement.id !== 'cached-search' && r.left >= 0 &&
                            r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
                            menu.scrollWidth <= menu.clientWidth + 1;
                        }"""), (width, height, path)
                        if path == "/":
                            page.locator(".mobile-lookup-toggle").tap()
                            assert page.locator("#code").is_visible() and page.locator("#full-audit").is_hidden()
                        assert page.evaluate("window.closeInvestmentMobileOverlay()")
                        assert page.locator("#cached-picker").get_attribute("open") is None
                    if path == "/":
                        page.locator(".mobile-data summary").tap()
                        assert page.locator("#refresh").is_visible()
                        page.locator(".mobile-data summary").tap()
                if screenshots and width in (360, 430, 850):
                    name = path.removeprefix("/").replace("/", "-").replace("?tab=", "").split("&")[0] or "stock"
                    page.screenshot(path=screenshots / f"{name}-{width}-{theme}.png", animations="disabled")
                checks.append((width, height, theme, path))
            context.close()
    context = browser.new_context(user_agent=MOBILE, is_mobile=True, has_touch=True)
    page = context.new_page()
    page.add_init_script("Object.defineProperty(navigator, 'userAgentData', {value: undefined})")
    page.route("**/*", lambda route: serve(route))
    page.goto(HOST + "/?mobile=0")
    assert not page.locator("html[data-mobile-layout]").count()
    assert page.locator("#valuation-price-overlay").get_attribute("aria-pressed") == "false"
    assert page.locator("#valuation-notes-toggle").get_attribute("aria-pressed") == "true"
    page.goto(HOST + "/")
    page.locator('html[data-mobile-layout="browser"]').wait_for()
    page.route("**/mobile.js", lambda route: route.abort())
    page.goto(HOST + "/")
    assert not page.locator("html[data-mobile-layout]").count()
    assert page.locator(".research-tabs").is_visible()
    context.close()
    return checks


def live_mobile(browser, screenshots):
    host = "http://127.0.0.1:8765"
    for theme in ("light", "dark"):
        context = browser.new_context(viewport={"width": 430, "height": 932}, is_mobile=True,
                                      has_touch=True, color_scheme=theme,
                                      user_agent=MOBILE + " InvestmentResearchAndroid/1")
        context.add_init_script(f"localStorage.setItem({THEME!r}, {theme!r})")
        page = context.new_page()
        page.route("**/*", lambda route: live_guard(route, market_reads=True))
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert page.goto(host + "/?code=601919").status == 200
        page.locator('html[data-mobile-layout="app"]').wait_for()
        plot = page.locator("#trend-panel .js-plotly-plot").first
        plot.wait_for()
        plot.scroll_into_view_if_needed()
        drag = plot.locator(".nsewdrag").first
        drag.tap(position={"x": 100, "y": 80})
        tooltip = plot.locator(".hoverlayer :is(.legend, .hovertext)").first
        tooltip.wait_for()
        assert "归母净利润" in tooltip.text_content()
        for selector in ("#valuation-price-overlay", "#valuation-notes-toggle",
                         "#shareholders-note", "#financing-note"):
            assert page.locator(f"details:not([open]) {selector}").count() == 1
        assert plot.evaluate("""el => !el._fullLayout.dragmode &&
            el._fullLayout.xaxis.fixedrange && el._fullLayout.yaxis.fixedrange""")
        assert page.locator(".mobile-nav").is_hidden()
        if screenshots:
            plot.screenshot(path=screenshots / f"live-stock-chart-{theme}.png")
        page.locator("#chart-title").tap()
        tooltip.wait_for(state="hidden")

        page.locator(".mobile-nav-handle").tap()
        page.get_by_role("button", name="更多", exact=True).tap()
        page.locator(".mobile-drawer").get_by_role("button", name="财务分析").tap()
        table = page.locator("#fs-table")
        table.locator("tbody tr").first.wait_for()
        cards = page.locator("#fs-metrics > .fs-metric")
        assert cards.count() == 7
        assert cards.locator(".fs-source-item").count() == 7
        assert cards.locator(".fs-metric-extra").count() == 0
        bar = page.locator("#fs-chart .barlayer .point path").first
        bar.scroll_into_view_if_needed()
        box = bar.bounding_box()
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.locator("#fs-history[open] #fs-history-chart.js-plotly-plot").wait_for()
        assert "历史趋势" in page.locator("#fs-history-title").text_content()
        page.locator("#fs-history form button").tap()
        dimensions = table.evaluate("""el => {
          const cell = el.querySelector('tbody tr > :first-child');
          const leftBefore = cell.getBoundingClientRect().left;
          el.scrollLeft = el.scrollWidth;
          return [el.scrollWidth, el.clientWidth, el.scrollLeft,
            Math.abs(cell.getBoundingClientRect().left - leftBefore)];
        }""")
        assert dimensions[0] > dimensions[1] and dimensions[2] > 0 and dimensions[3] <= 1, dimensions
        assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1
        if screenshots:
            table.screenshot(path=screenshots / f"live-statements-{theme}.png")
        assert not errors, errors
        context.close()


def login_fill(browser):
    """Exercise the APK's document-side port against an isolated NAS form."""
    page = browser.new_page()
    page.set_default_timeout(3200)
    login = HOST + "/nas/login"
    template = Path("web/pages/nas-login.html").read_text(encoding="utf-8").replace("__MESSAGE__", "")
    script = Path("android/app/src/main/assets/login-fill.js").read_text(encoding="utf-8")
    posts = []

    def intercept(route):
        if route.request.method != "GET":
            posts.append(route.request.method)
            route.abort()
        else:
            route.fulfill(content_type="text/html; charset=utf-8", body=template, headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
            })

    page.route("**/*", intercept)
    install = f"{script}({json.dumps(login)}, 'test-token')"
    for url in (HOST + "/", login + "?next=/", "https://other.test/nas/login"):
        page.goto(url)
        assert page.evaluate(install) is False
    page.goto(login)
    page.evaluate("document.forms[0].action = '/other'")
    assert page.evaluate(install) is False
    for case in ("changed", "background", "exit", "manual"):
        page.goto(login)
        assert page.evaluate(install) is True
        page.evaluate("""() => {
          const channel = new MessageChannel();
          window.received = [];
          window.sender = channel.port1;
          sender.onmessage = e => received.push(e.data);
          window.postMessage('test-token', location.origin, [channel.port2]);
        }""")
        page.wait_for_function("received[0] === 'ready'")
        if case == "changed":
            page.evaluate("document.forms[0].method = 'get'")
        sample = "模拟 & ' \" < > 123"
        page.evaluate("s => sender.postMessage(s)", sample)
        if case == "changed":
            page.wait_for_timeout(120)
            assert not page.locator("#password").input_value()
        else:
            page.wait_for_function("received[1] === 'filled'")
            assert page.locator("#password").input_value() == sample
            if case == "manual":
                page.locator("#password").fill("manual")
            if case == "exit":
                page.evaluate("window.dispatchEvent(new Event('pagehide'))")
            else:
                page.locator("#password").dispatch_event("investment-clear-fill")
            assert page.locator("#password").input_value() == ("manual" if case == "manual" else "")
    assert not posts
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--mobile", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--live-local", action="store_true")
    parser.add_argument("--live-mobile", action="store_true")
    parser.add_argument("--login-fill", action="store_true")
    parser.add_argument("--compare-revision")
    parser.add_argument("--geometry-only", action="store_true")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        if args.login_fill:
            login_fill(browser)
            print("Isolated form, private port, origin checks, page exit and no auto-submit passed")
        if args.compare_revision:
            originals = {
                name: subprocess.check_output(
                    ["git", "show", f"{args.compare_revision}:web/pages/{name}"],
                    encoding="utf-8",
                )
                for name in PAGES.values()
            }
            original = desktop(browser, templates=originals,
                               screenshots=args.screenshots / "before" if args.screenshots else None)
            updated = desktop(browser, screenshots=args.screenshots / "after" if args.screenshots else None)
            compare(original, updated)
            print(f"{len(original)} settled desktop views against {args.compare_revision}")
        if args.baseline:
            actual = desktop(browser, live_host="http://127.0.0.1:8765" if args.live_local else None)
            if args.record:
                args.baseline.write_text(json.dumps(actual, indent=2, ensure_ascii=False), encoding="utf-8")
            else:
                expected = json.loads(args.baseline.read_text(encoding="utf-8"))
                compare(expected, actual, ignore_image=args.geometry_only)
            print(f"{len(actual)} desktop views, screenshot hashes, element bounds, API paths and script errors")
        if args.mobile:
            checks = mobile(browser, args.screenshots)
            print(f"{len(checks)} mobile views and resource failure/opt-out fallback")
        if args.live_mobile:
            live_mobile(browser, args.screenshots)
            print("8765 live stock chart touch, financial table scroll and sticky column in both themes")
