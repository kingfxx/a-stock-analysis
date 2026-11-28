"""Local HTTP endpoints for the aluminum research page."""
import json
import secrets
import sqlite3
from urllib.parse import parse_qs

from stock_analysis import application as app
from stock_analysis.domains.research.sectors.aluminum.forecast import CODE, COMPANIES
from stock_analysis.infrastructure.storage import StorageError


PATH = '/api/aluminum-forecast'


def _company_code(query):
    values = query.pop('code', [CODE])
    if len(values) != 1 or values[0] not in COMPANIES:
        raise ValueError('仅支持中国铝业 601600 和云铝股份 000807')
    return values[0]


class AluminumRoutes:
    def _get_aluminum_forecast(self, parsed):
        if parsed.path != PATH:
            return False
        try:
            self._ai_host()
            query = parse_qs(parsed.query, keep_blank_values=True)
            code = _company_code(query)
            service = app.aluminum_forecast()
            if not query:
                result = service.read(code=code)
            elif set(query) == {'version'} and len(query['version']) == 1:
                result = service.read_version(int(query['version'][0]), code=code)
            elif set(query) == {'before'} and len(query['before']) == 1:
                result = service.directory(int(query['before'][0]), code=code)
            else:
                raise ValueError('查询参数无效')
            self._ai_reply(dict(result, session_token=app.LOCAL_SESSION_TOKEN))
        except ValueError as exc:
            self._ai_reply({'error': str(exc)}, 400)
        except LookupError as exc:
            self._ai_reply({'error': str(exc)}, 404)
        except (OSError, StorageError, sqlite3.DatabaseError) as exc:
            self._ai_reply({'error': str(exc)}, 503)
        return True

    def _post_aluminum_forecast(self, parsed):
        path = parsed.path
        if path not in {PATH + '/save', PATH + '/delete', PATH + '/refresh-quotes'}:
            return False
        try:
            self._ai_host()
            size = int(self.headers.get('Content-Length', '0'))
            if self.headers.get_content_type() != 'application/json' or not 0 < size <= 65536:
                raise ValueError('请提交有效 JSON')
            body = self.rfile.read(size)
            origin = self.headers.get('Origin')
            allowed = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
            if origin not in allowed or not secrets.compare_digest(
                    self.headers.get('X-Local-Session', '').encode(), app.LOCAL_SESSION_TOKEN.encode()):
                self._ai_reply({'error': '拒绝跨站或缺少本地会话的操作'}, 403)
                return True
            command = json.loads(body)
            if not isinstance(command, dict):
                raise ValueError('请求须为 JSON 对象')
            query = parse_qs(parsed.query, keep_blank_values=True)
            code = _company_code(query)
            if query:
                raise ValueError('查询参数无效')
            service = app.aluminum_forecast()
            if path.endswith('/save'):
                result = service.save(command, code=code)
            elif path.endswith('/delete') and set(command) == {'id'}:
                result = service.delete(command['id'], code=code)
            elif path.endswith('/refresh-quotes') and not command:
                result = service.refresh_quotes()
            else:
                raise ValueError('请求参数无效')
            self._ai_reply(result)
        except (ValueError, TypeError, OverflowError) as exc:
            self._ai_reply({'error': str(exc)}, 400)
        except LookupError as exc:
            self._ai_reply({'error': str(exc)}, 404)
        except (OSError, RuntimeError, StorageError, sqlite3.DatabaseError) as exc:
            self._ai_reply({'error': str(exc)}, 503)
        return True
