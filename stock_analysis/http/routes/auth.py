"""Routes for NAS login and session revocation."""
from html import escape
from urllib.parse import parse_qs

from stock_analysis.http.nas_access import COOKIE
from stock_analysis.infrastructure.nas_auth import LIFETIME
from stock_analysis.paths import WEB_ROOT


LOGIN = '/nas/login'
ACCOUNT = '/nas/account'
LOGOUT = '/nas/logout'
AUTH_PATHS = {LOGIN, ACCOUNT, LOGOUT}
_COOKIE_FLAGS = 'Path=/; Secure; HttpOnly; SameSite=Strict'


class AuthRoutes:
    def _nas_redirect(self, path, cookie=None):
        self.send_response(303)
        self.send_header('Location', path)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', '0')
        if cookie is not None:
            self.send_header('Set-Cookie', f'{COOKIE}={cookie}; {_COOKIE_FLAGS}; Max-Age={LIFETIME if cookie else 0}')
        self.end_headers()

    def _nas_form(self, name, status=200, message='', retry=0):
        template = (WEB_ROOT / 'pages' / name).read_text(encoding='utf-8')
        body = template.replace('__MESSAGE__', escape(message)).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy',
                         "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if retry:
            self.send_header('Retry-After', str(retry))
        self.end_headers()
        self.wfile.write(body)

    def _nas_auth_route(self, method, path, access):
        if (method, path) == ('GET', LOGIN):
            self._nas_form('nas-login.html')
        elif (method, path) == ('GET', ACCOUNT):
            self._nas_form('nas-account.html')
        elif (method, path) == ('POST', LOGOUT):
            from stock_analysis import application
            owner = access.token(self.headers)
            access.auth.revoke(owner)
            application.xueqiu_account.revoke(owner)
            self._nas_redirect(LOGIN, '')
        elif (method, path) == ('POST', LOGIN):
            self._nas_login(access)
        else:
            self._ai_reply({'error': '不支持此认证操作'}, 405)

    def _nas_login(self, access):
        length = int(self.headers['Content-Length'])
        try:
            if not 0 < length <= 2048 or self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode('ascii'), strict_parsing=True,
                              max_num_fields=1, errors='strict')
            password, = fields['password']
        except (ValueError, KeyError):
            self._nas_form('nas-login.html', 400, '登录请求无效。')
            return
        token, retry = access.auth.login(password, access.token(self.headers))
        if token:
            self._nas_redirect('/', token)
        elif retry:
            self._nas_form('nas-login.html', 429, '请稍候再试。', retry)
        else:
            self._nas_form('nas-login.html', 401, '密码错误。')
