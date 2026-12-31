"""HTTPS proxy trust and the NAS HTTP capability boundary."""
from http.cookies import CookieError, SimpleCookie
import re
import socket
from os.path import samestat
from socketserver import TCPServer, ThreadingMixIn
import stat
from urllib.parse import urlsplit
from stock_analysis.maintenance.database_restore import MAX_UPLOAD


COOKIE = '__Host-investment'
MAX_BODY = 8 * 1024**2
_RESTORE_UPLOAD = '/api/maintenance/restore/upload'
_LOCAL_WRITES = {
    '/api/maintenance/database-checks/run',
    '/api/maintenance/compact', '/api/maintenance/unfollowed',
    '/api/maintenance/stock-cleanup/preview', '/api/maintenance/stock-cleanup/execute',
    '/api/maintenance/source-archive/run', '/api/maintenance/source-archive/schedule',
    '/api/maintenance/source-archive/restore',
    _RESTORE_UPLOAD, '/api/maintenance/restore/preview', '/api/maintenance/restore/confirm',
    '/api/maintenance/restore/cancel',
    '/api/analysis/history/delete', '/api/business-judgment/history/delete',
    '/api/stock-groups',
    '/api/notes/document', '/api/notes/associate', '/api/notes/snapshot',
    '/api/portfolio/manual/trade', '/api/portfolio/manual/transfer',
    '/api/portfolio/import/preview', '/api/portfolio/import/confirm',
    '/api/portfolio/revaluation', '/api/portfolio/revaluation/delete',
    '/api/aluminum-forecast/save', '/api/aluminum-forecast/delete',
    '/api/shipping-forecast/save', '/api/shipping-forecast/delete',
}
_LOCAL_ONLY = {'/auth/callback'}
_MODEL_WRITES = {'/api/analysis', '/api/business-judgment', '/api/ai/preferences'}
_REPORT_PREPARE = '/api/analysis/prepare'
_MODEL_CANCEL = re.compile(r'/api/(?:analysis|business-judgment)/runs/[a-f0-9]{32}/cancel')
_COLLECTION_WRITES = {
    '/api/stock-collection', '/api/shipping-forecast/prepare-report', '/api/aluminum-forecast/refresh-quotes',
    '/api/maintenance/collections/xueqiu-account',
    '/api/maintenance/collections/run',
    '/api/maintenance/collections/cancel',
    '/api/maintenance/collections/rate-limit',
}
_SCHEDULE_WRITE = '/api/maintenance/collections/schedule'


class NasAccess:
    def __init__(self, origin, auth, *, collection=False, schedules=False, models=False):
        parts = urlsplit(origin)
        label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
        if (not re.fullmatch(r'https://' + label + r'(?:\.' + label + r')+(?::[1-9][0-9]{0,4})?', origin)
                or not parts.hostname or len(parts.hostname) > 253
                or parts.port == 443 or re.fullmatch(r'[\d.]+', parts.hostname)):
            raise ValueError('NAS 需要独立 HTTPS 主机名及规范端口')
        self.origin = origin
        self.host = parts.netloc
        self.auth = auth
        self.models = models
        self.report_prepare = models and collection
        self.write_paths = set(_LOCAL_WRITES)
        if models:
            self.write_paths.update(_MODEL_WRITES)
        if collection:
            self.write_paths.update(_COLLECTION_WRITES)
        if self.report_prepare:
            self.write_paths.add(_REPORT_PREPARE)
        if schedules:
            self.write_paths.add(_SCHEDULE_WRITE)

    def trusted(self, headers):
        return (headers.get_all('Host') == [self.host]
                and headers.get_all('X-Forwarded-Host') == [self.host]
                and headers.get_all('X-Forwarded-Proto') == ['https']
                and not any(name in headers for name in
                            ('Forwarded', 'X-Forwarded-Port', 'X-Forwarded-For', 'X-Real-IP')))

    def same_origin(self, headers):
        return (headers.get_all('Origin') == [self.origin]
                and headers.get_all('Sec-Fetch-Site') in (None, ['same-origin']))

    @staticmethod
    def token(headers):
        values = headers.get_all('Cookie', [])
        if len(values) != 1:
            return None
        value = values[0]
        if len(value) > 4096 or len(re.findall(r'(?:^|;\s*)' + COOKIE + '=', value)) != 1:
            return None
        try:
            morsel = SimpleCookie(value).get(COOKIE)
        except CookieError:
            return None
        return morsel.value if morsel else None

    def admit(self, handler, path, method, is_auth_path):
        headers = handler.headers
        upload = method == 'POST' and path == _RESTORE_UPLOAD
        if not self.trusted(headers) or not handler.path.startswith('/') or handler.path.startswith('//'):
            handler._ai_reply({'error': 'NAS 代理请求无效'}, 403)
            return False
        if method in ('POST', 'PUT'):
            if not self.same_origin(headers):
                handler._ai_reply({'error': '拒绝跨站写入'}, 403)
                return False
            lengths = headers.get_all('Content-Length', [])
            if ('Transfer-Encoding' in headers or len(lengths) != 1
                    or not re.fullmatch(r'[0-9]{1,10}' if upload else r'[0-9]{1,8}', lengths[0])):
                handler._ai_reply({'error': '请求长度无效'}, 400)
                return False
            if int(lengths[0]) > (MAX_UPLOAD if upload else MAX_BODY):
                handler._ai_reply({'error': '请求过大'}, 413)
                return False
        if path == '/nas/login' and method in ('GET', 'POST'):
            return True
        if not self.auth.valid(self.token(headers)):
            if method == 'GET' and not path.startswith('/api/') and 'text/html' in headers.get('Accept', ''):
                handler._nas_redirect('/nas/login')
            else:
                handler._ai_reply({'error': '请先登录 NAS'}, 401)
            return False
        if method == 'PUT' and path != '/api/notes/document':
            handler._ai_reply({'error': '不支持此写入方法'}, 405)
            return False
        if (path in _LOCAL_ONLY or (path == '/api/ai/models' and not self.models)
                or (method != 'GET' and not is_auth_path and path not in self.write_paths
                    and not (self.models and method == 'POST' and _MODEL_CANCEL.fullmatch(path)))):
            handler._ai_reply({'error': '此操作未在 NAS 开放'}, 403)
            return False
        if method != 'GET' and not is_auth_path:
            expected = 'application/octet-stream' if upload else 'application/json'
            if headers.get_content_type() != expected:
                handler._ai_reply({'error': '备份上传需要 SQLite 文件' if upload else 'NAS 写入需要 JSON'}, 415)
                return False
        return True


class NasUnixServer(ThreadingMixIn, TCPServer):
    """Private HTTP upstream. Only the TLS proxy gets the socket volume."""
    daemon_threads = True
    request_queue_size = 32
    address_family = getattr(socket, 'AF_UNIX', None)

    def __init__(self, path, handler, access, port, notes_root):
        self.path = path
        self.server_port = port
        self.nas_access = access
        self.notes_root = notes_root
        self.bound_socket = None
        if path.is_symlink():
            raise RuntimeError('NAS 代理套接字路径无效')
        if path.exists():
            if not stat.S_ISSOCK(path.stat().st_mode):
                raise RuntimeError('NAS 代理套接字路径无效')
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.settimeout(1)
                    probe.connect(str(path))
                except ConnectionRefusedError:
                    path.unlink()
                else:
                    raise RuntimeError('NAS 代理套接字已在使用')
        super().__init__(str(path), handler)
        try:
            path.chmod(0o600)
        except OSError:
            self.server_close()
            raise

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(15)
        return connection, address

    def server_bind(self):
        super().server_bind()
        self.bound_socket = self.path.lstat()

    def server_close(self):
        super().server_close()
        if self.bound_socket is not None and self.path.exists() and samestat(self.bound_socket, self.path.lstat()):
            self.path.unlink()
