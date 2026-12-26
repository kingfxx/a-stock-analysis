"""Authorize a fresh ChatGPT session on the browser host and pipe it to NAS."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from stock_analysis.domains.research.ai.ai_provider import ChatGPTProvider, PLAN_SCOPE


class TransferSession:
    """Keep transferable credentials in memory until the importer accepts them."""
    record = None

    def load(self):
        return self.record

    def save(self, record):
        self.record = record


def authorize(command, port):
    credentials = TransferSession()

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            target = urlsplit(self.path)
            if target.path != '/auth/callback' or self.headers.get_all('Host') != [f'127.0.0.1:{listener.server_port}']:
                self.send_error(404)
                return
            try:
                query = parse_qs(target.query, max_num_fields=20)
                if len(target.query) > 16384 or any(len(values) != 1 for values in query.values()):
                    raise ValueError('invalid callback')
                provider.callback({key: values[0] for key, values in query.items()})
                if PLAN_SCOPE not in credentials.record['scopes'] or not credentials.record.get('refresh_token'):
                    credentials.record = None
                    raise ValueError('plan permission required')
            except Exception:
                message = '授权未完成。请回终端检查，并确认同意使用 ChatGPT 套餐额度。'
                self.send_response(400)
            else:
                message = 'ChatGPT 授权已完成。请回终端确认 NAS 导入结果。'
                self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(message.encode())

        def log_message(self, *_):
            pass

        def setup(self):
            self.request.settimeout(5)
            super().setup()

    with TemporaryDirectory(prefix='investment-nas-oauth-') as registration:
        provider = ChatGPTProvider(registration, credentials=credentials)
        with HTTPServer(('127.0.0.1', port), Callback) as listener:
            listener.timeout = 1
            url = provider.connect(listener.server_port)['authorization_url']
            if not webbrowser.open(url):
                raise SystemExit('无法打开本机浏览器，授权未开始。')
            print('请在新打开的本机浏览器标签页授权使用 ChatGPT 套餐额度，回调监听保留 10 分钟。', flush=True)
            deadline = time.monotonic() + 600
            while provider.pending and time.monotonic() < deadline:
                listener.handle_request()
            if provider.pending:
                raise SystemExit('等待浏览器回调超时。请重新运行授权工具，并使用新打开的页面。')
        if not credentials.record:
            raise SystemExit('未取得可交接的 ChatGPT 套餐授权。')
        payload = json.dumps(credentials.record).encode()
        if subprocess.run(command, input=payload).returncode:
            raise SystemExit('NAS 授权导入失败，请检查终端输出。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=0, help='本机回环端口，默认选用空闲端口')
    parser.add_argument('importer', nargs=argparse.REMAINDER, help='-- 之后是从标准输入导入的 Docker 或 SSH 命令')
    options = parser.parse_args()
    if not options.importer or options.importer[0] != '--' or len(options.importer) < 2:
        parser.error('请在 -- 后提供授权导入命令')
    authorize(options.importer[1:], options.port)


if __name__ == '__main__':
    main()
