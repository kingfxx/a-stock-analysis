"""Existing pages HTTP handlers; request contracts are unchanged."""
from __future__ import annotations

from stock_analysis.http.assets import asset_path
from urllib.parse import parse_qs
import gzip
from functools import lru_cache
from plotly.offline import get_plotlyjs
from stock_analysis.domains.research.sectors.aluminum.forecast import COMPANIES
from stock_analysis.http import rendering


@lru_cache(maxsize=2)
def _plotly_body(compressed=False):
    if compressed:
        return gzip.compress(_plotly_body(), compresslevel=3)
    return get_plotlyjs().encode('utf-8')


class PagesRoutes:

    def _get_mobile_assets(self, parsed):
        content_types = {
            '/mobile.css': 'text/css; charset=utf-8',
            '/mobile.js': 'text/javascript; charset=utf-8',
        }
        if parsed.path not in content_types:
            return False
        self._send_body(200, asset_path(parsed.path[1:]).read_bytes(), content_types[parsed.path])
        return True

    def _get_vendor_notes(self, parsed):
        if parsed.path.startswith('/vendor/notes/'):
            filename = parsed.path.removeprefix('/vendor/notes/')
            if filename not in {'codemirror.js', 'markdown-mode.js', 'markdown-it.js', 'footnote.js', 'purify.js', 'codemirror.css'}:
                self.send_error(404); return True
            body = (asset_path('vendor/notes/' + filename)).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/css' if filename.endswith('.css') else 'text/javascript')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers(); self.wfile.write(body); return True
        return False

    def _get_indices_page(self, parsed):
        if parsed.path in {'/indices','/indices.js','/indices.css','/active-etfs.js','/active-etfs.css','/congestion.js'}:
            name='indices.html' if parsed.path=='/indices' else parsed.path.lstrip('/')
            if parsed.path == '/indices':
                sidebar = rendering.research_sidebar('indices', nas_account=getattr(self, '_nas_admitted', False))
                body = rendering.mobile_page(asset_path(name).read_text(encoding='utf-8')).replace(
                    '__RESEARCH_SIDEBAR__', sidebar).encode('utf-8')
            else:
                body=(asset_path(name)).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type',{'html':'text/html; charset=utf-8','js':'text/javascript; charset=utf-8','css':'text/css; charset=utf-8'}[name.rsplit('.',1)[1]])
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            self.wfile.write(body)
            return True
        return False

    def _get_plotly_min_js(self, parsed):
        status = 200
        if parsed.path == "/plotly.min.js":
            body = _plotly_body()
            content_type = "text/javascript; charset=utf-8"
            cache = 'private, max-age=86400' if parsed.query == rendering.PLOTLY_QUERY else 'public, max-age=86400'
            self._send_body(status, body, content_type, cache=cache, compress=True, gzip_body=lambda: _plotly_body(True))
            return True
        return False

    def _get_stock_picker_js(self, parsed):
        status = 200
        if parsed.path in {"/stock-picker.js", "/stock-picker-valuation.js", "/xueqiu.js", "/xueqiu-account.js"}:
            body = asset_path(parsed.path[1:]).read_bytes()
            content_type = "text/javascript; charset=utf-8"
            self._send_body(status, body, content_type)
            return True
        return False

    def _get_samples_industry_summary_html(self, parsed):
        status = 200
        if parsed.path == "/samples/industry-summary.html":
            body = (asset_path('samples/industry-summary.html')).read_bytes()
            content_type = "text/html; charset=utf-8"
            self._send_body(status, body, content_type)
            return True
        return False

    def _get_home(self, parsed):
        status = 200
        if parsed.path == "/":
            query = parse_qs(parsed.query)
            code = query.get("code", ["601919"])[0]
            if query.get('tab') == ['aluminum-forecast'] and code in COMPANIES:
                body = (rendering.mobile_page(asset_path('aluminum-forecast.html').read_text(encoding='utf-8'))
                        .replace('__COMPANY_CODE__', code)
                        .replace('__COMPANY_NAME__', COMPANIES[code]).encode('utf-8'))
            elif query.get('tab')==['shipping-forecast'] and code=='601919':
                body = rendering.mobile_page(asset_path('shipping-forecast.html').read_text(encoding='utf-8')).encode('utf-8')
            else:
                nas = getattr(self, '_nas_admitted', False)
                body = rendering.render_page(
                    code, not nas and query.get("refresh") == ["1"], nas_account=nas,
                    industry_entry=query.get('tab') == ['industry'],
                    defer=query.get('tab', ['trend']) == ['trend'],
                ).encode('utf-8')
            content_type = "text/html; charset=utf-8"
            self._send_body(status, body, content_type, compress=True)
            return True
        return False
