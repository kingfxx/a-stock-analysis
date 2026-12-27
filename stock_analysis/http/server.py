"""Loopback HTTP protocol adapter and server entrypoint."""
from __future__ import annotations

from stock_analysis.runtime import run_server
from stock_analysis.infrastructure.runtime_settings import runtime_settings
import gzip
import json
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from stock_analysis import application as app
from stock_analysis.http.routes import dispatch
from stock_analysis.http.routes.auth import AUTH_PATHS, AuthRoutes
from stock_analysis.http.nas_access import NasUnixServer
from stock_analysis.http.routes.shipping import ShippingRoutes
from stock_analysis.http.routes.aluminum import AluminumRoutes
from stock_analysis.http.routes.notes import NotesRoutes
from stock_analysis.http.routes.maintenance import MaintenanceRoutes
from stock_analysis.http.routes.research import ResearchRoutes
from stock_analysis.http.routes.indices import IndicesRoutes
from stock_analysis.http.routes.industries import IndustriesRoutes
from stock_analysis.http.routes.stocks import StocksRoutes
from stock_analysis.http.routes.pages import PagesRoutes
from stock_analysis.http.routes.portfolio import PortfolioRoutes


class Handler(AuthRoutes, ShippingRoutes, AluminumRoutes, NotesRoutes, MaintenanceRoutes, ResearchRoutes, IndicesRoutes, IndustriesRoutes, StocksRoutes, PagesRoutes, PortfolioRoutes, BaseHTTPRequestHandler):

    def _allowed_origins(self):
        access = getattr(self.server, 'nas_access', None)
        if access:
            return {access.origin}
        port = self.server.server_port
        return {f'http://127.0.0.1:{port}', f'http://localhost:{port}'}

    def _maintenance_auth(self):
        self._ai_host()
        if self.headers.get('Origin') not in self._allowed_origins() or not secrets.compare_digest(self.headers.get('X-Local-Session', '').encode(), app.LOCAL_SESSION_TOKEN.encode()):
            raise ValueError('拒绝跨站或无本地会话的维护操作，请刷新页面')

    def _dispatch(self, method):
        access = getattr(self.server, 'nas_access', None)
        if getattr(self.server, 'nas_isolated', False) and not access:
            self._ai_reply({'error': 'NAS 隔离验证中'}, 503)
            return
        auth_path = False
        if access:
            path = self.path.partition('?')[0]
            auth_path = path in AUTH_PATHS
            if not access.admit(self, path, method, auth_path):
                return
            self._nas_admitted = not auth_path
        gate = getattr(self.server, 'request_gate', None)
        if method == 'GET' and urlparse(self.path).path == '/api/maintenance/restore/status':
            try:
                self._ai_host()
                self._ai_reply(self.server.restore_manager.state)
            except ValueError as exc:
                self._ai_reply({'error': str(exc)}, 400)
            return
        if gate and (not gate.enter()):
            self._ai_reply({'error': '后台维护正在执行，请稍候', 'restoring': True}, 503)
            return
        try:
            if auth_path:
                self._nas_auth_route(method, path, access)
            elif method == 'PUT':
                self._do_POST()
            else:
                getattr(self, '_do_' + method)()
        finally:
            if gate:
                gate.leave()

    def do_POST(self):
        self._dispatch('POST')

    def do_GET(self):
        self._dispatch('GET')

    def do_PUT(self):
        if getattr(self.server, 'nas_access', None):
            self._dispatch('PUT')
        elif urlparse(self.path).path != '/api/notes/document':
            self.send_error(405)
        else:
            self._dispatch('POST')

    def log_request(self, code='-', size='-'):
        try:
            if int(code) < 400:
                return
        except (TypeError, ValueError):
            pass  # Keep diagnostics if the response status is unknown.
        super().log_request(code, size)

    def log_message(self, format, *args):
        if getattr(self.server, 'nas_access', None) or urlparse(getattr(self, 'path', '')).path == '/auth/callback':
            return
        super().log_message(format, *args)

    def _ai_reply(self, data, status=200):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _ai_host(self):
        if getattr(self.server, 'nas_access', None):
            if not getattr(self, '_nas_admitted', False):
                raise ValueError('NAS 会话无效')
            return
        port = self.server.server_port
        if self.headers.get('Host') not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            raise ValueError('不允许此 Host 访问本地 AI 接口')

    def _send_body(self, status, body, content_type, *, cache='no-store', compress=False):
        self.send_response(status)
        if compress and len(body) >= 16384:
            self.send_header('Vary', 'Accept-Encoding')
            for item in self.headers.get('Accept-Encoding', '').split(','):
                match = re.fullmatch(r'gzip(?:\s*;\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?', item.strip(), re.I)
                if match and float(match[1] or '1') > 0:
                    body = gzip.compress(body, compresslevel=3)
                    self.send_header('Content-Encoding', 'gzip')
                    break
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.end_headers()
        self.wfile.write(body)

    def _do_GET(self):
        dispatch.get(self)

    def _do_POST(self):
        dispatch.post(self)

def serve(port: int=8765, open_browser: bool=False, *, control=None, nas_check=None,
          nas_access=None, proxy_socket=None, notes_root=None):
    policy = runtime_settings()
    if policy.isolated and (not nas_check or open_browser):
        raise RuntimeError('NAS 必须使用隔离启动入口')
    server_factory = ThreadingHTTPServer
    clear_state = app._clear_runtime_services
    if nas_access:
        if not policy.isolated or not proxy_socket or not notes_root:
            raise RuntimeError('NAS 代理配置不完整')

        def server_factory(address, handler):
            return NasUnixServer(proxy_socket, handler, nas_access, address[1], notes_root)

        def clear_state():
            nas_access.auth.revoke_all()
            app._clear_runtime_services()

    return run_server(
        port, open_browser, database_path=app.settings.DATABASE_PATH,
        handler=Handler, server_factory=server_factory,
        initialize=app._initialize_runtime, activity_check=app._restore_activity,
        management_factory=app.collection_management,
        clear_state=clear_state, open_url=webbrowser.open,
        idle_cleanup=app._expire_idle_caches,
        control=control, shutdown_activity=app._release_activity if policy.isolated else app._shutdown_activity,
        policy=policy, nas_check=nas_check, database_checks_factory=app.database_checks,
    )
