"""Verify the local HTTPS proxy with disposable volumes and a synthetic password."""
import argparse
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlencode
from uuid import uuid4


NAS = Path(__file__).resolve().parents[1]
HOST = 'investment.test'
ADMIN_CLI = """
from pathlib import Path
import sys
from unittest.mock import patch
import nas
password = sys.stdin.read()
with patch('getpass.getpass', return_value=password), patch.object(sys.stdin, 'isatty', return_value=True):
    nas.main()
"""


def smoke(root, image, port, openssl):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', port))
    origin = f'https://{HOST}:{port}'
    project = 'nas-p4-' + uuid4().hex[:10]
    password = secrets.token_urlsafe(24)
    replacement = secrets.token_urlsafe(24)
    identity = str(uuid4())
    for name in ('data', 'notes', 'config', 'secrets', 'tls'):
        (root / name).mkdir()
    for role in ('data', 'notes', 'secrets'):
        (root / role / '.nas-target').write_text(f'{role}:{identity}', encoding='ascii')
    (root / 'config' / 'instance-id').write_text(identity, encoding='ascii')
    tls = root / 'tls'
    result = subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                             '-subj', f'/CN={HOST}', '-addext', f'subjectAltName=DNS:{HOST}',
                             '-keyout', str(tls / 'privkey.pem'), '-out', str(tls / 'fullchain.pem')],
                            capture_output=True, timeout=20)
    result.check_returncode()
    transport = ssl.create_default_context(cafile=str(tls / 'fullchain.pem'))
    env = dict(os.environ, NAS_IMAGE=image, NAS_ROOT=str(root), NAS_TLS_ROOT=str(tls),
               NAS_UID='65532', NAS_GID='65532', NAS_ORIGIN=origin, NAS_HTTPS_PORT=str(port),
               COMPOSE_DISABLE_ENV_FILE='1', COMPOSE_ANSI='never')
    command = ['docker', 'compose', '-p', project, '-f', str(NAS / 'test' / 'compose.yaml'),
               '-f', str(NAS / 'test' / 'compose.proxy.yaml')]

    def compose(*args, input=None, reject=None):
        result = subprocess.run([*command, *args], env=env, input=input, capture_output=True, timeout=120)
        output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
        if reject:
            if not result.returncode or reject not in output:
                raise RuntimeError(f'Expected refusal: {reject}\n{output}')
        elif result.returncode:
            raise RuntimeError(output)
        return result.stdout.decode('utf-8')

    def call(path, method='GET', body=None, **headers):
        client = HTTPSConnection(HOST, port, context=transport, timeout=12)
        client._create_connection = lambda _, *options: socket.create_connection(('127.0.0.1', port), *options)
        try:
            client.request(method, path, body, headers)
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            client.close()

    def expect(status, path, method='GET', body=None, **headers):
        actual, response_headers, content = call(path, method, body, **headers)
        if actual != status:
            raise AssertionError(f'{method} {path}: expected {status}, got {actual}')
        assert response_headers['Cache-Control'] == 'no-store'
        return response_headers, content

    def login(value, status=303, **headers):
        result, _ = expect(status, '/nas/login', 'POST', urlencode({'password': value}),
                           Origin=origin, **{'Content-Type': 'application/x-www-form-urlencoded', **headers})
        if status == 303:
            cookie = result['Set-Cookie']
            assert cookie.startswith('__Host-investment=')
            assert all(flag in cookie for flag in ('Secure', 'HttpOnly', 'SameSite=Strict', 'Path=/'))
            assert 'Domain=' not in cookie
            return cookie.partition(';')[0]
        return result

    def ready():
        deadline = monotonic() + 50
        while monotonic() < deadline:
            try:
                if call('/nas/login')[0] == 200:
                    return
            except OSError:
                pass
            sleep(.5)
        raise RuntimeError('HTTPS did not become ready\n' + compose('logs', '--tail', '15'))

    def admin(action, value, reject=None):
        return compose('run', '--pull', 'never', '--rm', '-T', '--entrypoint', 'python',
                       'investment', '-c', ADMIN_CLI, action, input=value.encode(), reject=reject)

    def control(action):
        return compose('exec', '-T', 'investment', 'python', '/app/nas.py', action)

    def check_proxy_limit():
        # Hold the request bodies in flight while the proxy counts active requests.
        active = []
        try:
            partial = (f'POST /nas/login HTTP/1.1\r\nHost: {HOST}:{port}\r\n'
                       'Content-Length: 20\r\n\r\n').encode('ascii')
            for _ in range(16):
                connection = socket.create_connection(('127.0.0.1', port), timeout=3)
                active.append(transport.wrap_socket(connection, server_hostname=HOST))
                active[-1].sendall(partial)
            expect(429, '/nas/login')
        finally:
            for connection in active:
                connection.close()

    try:
        compose('run', '--pull', 'never', '--rm', '-T', 'investment', 'create')
        compose('run', '--pull', 'never', '--rm', '-T', 'investment', 'serve', reject='管理员未配置')
        admin('auth-init', password)
        admin('auth-init', password, reject='管理员已初始化')
        (root / 'notes' / 'evidence.txt').write_text('synthetic-private-note-file', encoding='utf-8')
        (root / 'data' / 'notes-settings.json').write_text('{"directory":"/config"}', encoding='utf-8')
        compose('up', '--pull', 'never', '-d')
        ready()
        app = compose('ps', '-q', 'investment').strip()
        inspected = json.loads(subprocess.check_output(['docker', 'inspect', app]))[0]
        assert inspected['HostConfig']['NetworkMode'] == 'none'
        assert not inspected['HostConfig']['PortBindings']
        assert compose('port', 'proxy', '8443').strip() == f'127.0.0.1:{port}'
        if socket.has_ipv6:
            with socket.socket(socket.AF_INET6) as connection:
                connection.settimeout(2)
                assert connection.connect_ex(('::1', port)) != 0
        compose('exec', '-T', 'investment', 'python', '-c',
                'import socket; s=socket.socket(); assert s.connect_ex(("127.0.0.1",8765)) != 0')
        admin('auth-reset', replacement, reject='Another application')
        check_proxy_limit()
        expect(303, '/', Accept='text/html')
        for path in ('/', '/api/notes', '/api/notes/resource?path=evidence.txt', '/portfolio',
                     '/api/research-reports', '/research-reports/synthetic.pdf',
                     '/api/maintenance/restore/status', '/plotly.min.js',
                     '/vendor/notes/codemirror.js', '/api/maintenance/backups'):
            expect(401, path)
        expect(401, '/api/notes/document', 'PUT', '{}', Origin=origin)
        expect(401, '/api/stock-groups', 'POST', '{}', Origin=origin)
        expect(403, '/nas/login', Host='localhost:8768', **{'X-Forwarded-Host': f'{HOST}:{port}'})
        login_headers, _ = expect(200, '/nas/login', **{'X-Forwarded-Proto': 'http', 'Forwarded': 'proto=http'})
        assert login_headers['Referrer-Policy'] == 'same-origin'
        expect(403, '/nas/login', 'POST', 'password=synthetic', Origin='https://elsewhere.test')
        expect(403, '/nas/login', 'POST', 'password=synthetic', Origin='null')
        for _ in range(4):
            login('synthetic-bad-password', 401)
        assert login('synthetic-bad-password', 429)['Retry-After'] == '60'
        login(password, 429)
        compose('restart', 'investment')
        ready()
        first = login(password)
        second = login(password)
        home_headers, home = expect(200, '/', Cookie=first)
        assert home_headers['Referrer-Policy'] == 'no-referrer' and b'/nas/account' in home
        account_headers, account = expect(200, '/nas/account', Cookie=second)
        assert account_headers['Referrer-Policy'] == 'same-origin' and b'name="password"' not in account
        assert expect(200, '/api/notes/resource?path=evidence.txt', Cookie=second)[1] == b'synthetic-private-note-file'
        expect(400, '/api/notes/resource?path=..%2Fconfig%2Finstance-id', Cookie=first)
        expect(404, '/vendor/notes/anything.js', Cookie=first)
        expect(200, '/api/maintenance/restore/status', Cookie=second)
        expect(403, '/api/stock-groups', 'POST', '{}', Cookie=first, Origin='https://elsewhere.test')
        expect(403, '/api/stock-groups', 'POST', '{}', Cookie=first)
        expect(415, '/api/stock-groups', 'POST', 'form=body', Cookie=first, Origin=origin)
        expect(413, '/api/stock-groups', 'POST', b'x' * (8 * 1024**2 + 1), Cookie=first, Origin=origin)
        headers = {'Content-Type': 'application/json', 'Origin': origin, 'Cookie': first}
        for path in ('/api/stocks/initialize', '/api/maintenance/collections/run',
                     '/api/maintenance/restore/upload', '/api/ai/connect',
                     '/api/notes/settings/apply', '/api/aluminum-forecast/refresh-quotes'):
            expect(403, path, 'POST', '{}', **headers)
        expect(403, '/auth/callback', Cookie=first)
        expect(405, '/api/stock-groups', 'PUT', '{}', **headers)
        expect(200, '/api/stock-groups', 'POST', '{"action":"create","name":"P4 rehearsal"}', **headers)
        note_settings = json.loads(expect(200, '/api/notes/settings', Cookie=first)[1])
        assert note_settings['directory'] == '/notes'
        draft = json.dumps(dict(code='600000', content='synthetic NAS note', version=None,
                                directory_version=note_settings['directory_version']))
        expect(200, '/api/notes/document', 'PUT', draft,
               **{**headers, 'X-Local-Session': note_settings['session_token']})
        assert 'synthetic NAS note' in json.loads(expect(200, '/api/notes/document?code=600000', Cookie=second)[1])['content']
        assert control('freeze').strip() == 'ok'
        expect(503, '/api/notes', Cookie=first)
        expect(401, '/api/maintenance/restore/status')
        expect(200, '/api/maintenance/restore/status', Cookie=first)
        assert control('resume').strip() == 'ok'
        new_first = login(password, Cookie=first)
        expect(401, '/api/notes', Cookie=first)
        expect(200, '/api/notes', Cookie=second)
        cleared, _ = expect(303, '/nas/logout', 'POST', '', Cookie=new_first, Origin=origin)
        assert 'Max-Age=0' in cleared['Set-Cookie']
        expect(401, '/api/notes', Cookie=new_first)
        expect(200, '/api/notes', Cookie=second)
        compose('stop', 'investment')
        admin('auth-reset', replacement)
        compose('up', '--pull', 'never', '-d', 'investment')
        ready()
        expect(401, '/api/notes', Cookie=second)
        login(password, 401)
        expect(200, '/api/notes', Cookie=login(replacement))
        logs = compose('logs')
        assert not any(value in logs for value in (password, replacement, second, 'synthetic-private-note-file'))
        print('Passed: TLS and loopback, private paths, origin, body size and concurrency, local writes, '
              'freeze, two devices, logout, password rotation and log redaction.', flush=True)
    finally:
        compose('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', required=True)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--openssl', default='openssl')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='nas-p4-') as root:
        smoke(Path(root), args.image, args.port, args.openssl)
