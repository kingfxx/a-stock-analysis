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


def smoke(root, image, port, openssl, *, checklist=None, generation_attempts=1, business=False):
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
    if checklist:
        command.extend(('-f', str(NAS / 'test' / 'compose.ai.yaml')))
    if checklist == 'mock':
        import shutil

        mock = root / 'model-mock'
        mock.mkdir()
        shutil.copyfile(NAS.parents[1] / 'tests/fixtures/nas_checklist_model.py', mock / 'sitecustomize.py')
        env['NAS_MODEL_MOCK'] = str(mock)
        override = root / 'compose.mock.yaml'
        override.write_text('''services:
  investment:
    network_mode: !reset null
    networks: [checklist-mock]
    environment:
      PYTHONPATH: /model-mock:/app
    volumes:
      - type: bind
        source: ${NAS_MODEL_MOCK:?}
        target: /model-mock
        read_only: true
networks:
  checklist-mock:
    internal: true
''', encoding='utf-8')
        command.extend(('-f', str(override)))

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

    def check_analysis():
        endpoint = '/api/business-judgment' if business else '/api/analysis'
        other_endpoint = '/api/analysis' if business else '/api/business-judgment'
        feature = 'Business judgment' if business else 'Checklist'
        seed = '''
from stock_analysis.infrastructure.storage import Database, SyncKey, SyncResult
db = Database()
identity = db.ensure_instrument('600900', 'Checklist test company')
key = SyncKey(identity, 'financial:merged', 'legacy')
run = db.start_sync(key, parser_version='test', methodology_version='test')
period = '2025-12-31'
row = {'period': period, 'raw_json': {'period': period, 'publish_date': '2026-04-01',
       'revenue_ytd': 400, 'profit_ytd': 80, 'equity': 200}}
db.complete_sync(run, SyncResult(1, period, period, period),
                 lambda conn: db.upsert_financial_reports(conn, key, run, [row]))
'''
        if business:
            seed = "from stock_analysis.infrastructure.storage import Database; Database().ensure_instrument('600900', '华能水电')"
        compose('run', '--pull', 'never', '--rm', '--no-deps', '-T', '--entrypoint', 'python', 'investment', '-c', seed)
        import_args = ('run', '--pull', 'never', '--rm', '--no-deps', '-T', 'investment', 'ai-import')
        if checklist == 'live':
            from deploy.nas.tools.authorize_chatgpt import authorize

            os.environ.update({key: value for key, value in env.items() if key.startswith(('NAS_', 'COMPOSE_'))})
            authorize([*command, *import_args], 0)
        else:
            record = dict(client_id='oaiapp_test', subject='account', account_ref='test-account',
                          access_token='expired', refresh_token='first-refresh', id_token='identity',
                          scopes=['chatgpt.tokens.use.direct'], expires_at=0)
            compose(*import_args, input=json.dumps(record).encode())
        compose('up', '--pull', 'never', '-d')
        ready()

        def generate(headers, model):
            _, result = expect(202, endpoint, 'POST', json.dumps({'code': '600900', 'model': model,
                               'request_key': uuid4().hex, 'force': True}), **headers, Origin=origin,
                               **{'Content-Type': 'application/json'})
            run_id = json.loads(result)['id']
            deadline = monotonic() + (990 if business else 210)
            while monotonic() < deadline:
                saved = json.loads(expect(200, f'{endpoint}/runs/{run_id}', **headers)[1])
                if saved['status'] not in {'queued', 'running', 'validating'}:
                    return saved
                sleep(1)
            raise TimeoutError(f'{feature} did not reach a terminal state')

        ids = []
        generations = 1 if business and checklist == 'live' else 2
        for attempt in range(generations):
            cookie = login(password)
            headers = {'Cookie': cookie}
            settings = json.loads(expect(200, '/api/ai/status', **headers)[1])
            assert settings['plan_authorized'] and settings['nas_authorization']
            assert 'session_token' not in settings
            if attempt == 0:
                catalog = json.loads(expect(200, '/api/ai/models', **headers)[1])['models']
                model = next((item['slug'] for item in catalog if 'mini' in item['slug']), catalog[0]['slug'])
                expect(200, '/api/ai/preferences', 'POST', json.dumps({'model': model}),
                       **headers, Origin=origin, **{'Content-Type': 'application/json'})
            else:
                assert settings['model'] == model
            overview = json.loads(expect(200, f'{endpoint}?code=600900', **headers)[1])
            assert overview['nas_authorization'] and not overview.get('read_only')
            for route in ('/api/analysis/prepare', '/api/ai/connect'):
                expect(403, route, 'POST', '{}', **headers, Origin=origin, **{'Content-Type': 'application/json'})
            for retry in range(generation_attempts):
                saved = generate(headers, model)
                transient = saved['error'] in ('模型请求中断或网络不可用，请手动重试', '响应流中断，未收到成功终态')
                if not transient or retry + 1 == generation_attempts:
                    break
                print('Model stream interrupted. Retrying in the same authorized container.', flush=True)
            assert saved['status'] == 'succeeded', saved.get('error') or saved['status']
            if business:
                assert saved['result']['retrieval']['pipeline']['model_calls'] == 2
                assert saved['result']['retrieval']['pipeline']['strict_schema']
                assert len([source for source in saved['result']['sources'] if source['origin'] == 'web_search']) >= 3
            else:
                assert len(saved['result']['items']) == 18
            ids.append(saved['id'])
            expect(400, f"{other_endpoint}/runs/{saved['id']}", **headers)
            print(f'{feature} generation {attempt + 1} passed.', flush=True)
            if attempt + 1 < generations:
                compose('restart', 'investment')
                ready()
        history = json.loads(expect(200, f'{endpoint}/history?code=600900', Cookie=cookie)[1])
        assert set(ids) <= {row['id'] for row in history['items']}
        other_history = json.loads(expect(200, f'{other_endpoint}/history?code=600900', Cookie=cookie)[1])
        assert not other_history['items']
        print(f'Passed ({checklist}): one authorization import, {generations} saved {feature} run(s).', flush=True)

    try:
        compose('run', '--pull', 'never', '--rm', '-T', 'investment', 'create')
        compose('run', '--pull', 'never', '--rm', '-T', 'investment', 'serve', reject='管理员未配置')
        admin('auth-init', password)
        if checklist:
            check_analysis()
            return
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
        _, page = expect(200, '/portfolio', Cookie=first)
        for resource in ('/portfolio.js', '/plotly.min.js', '/research-theme.css'):
            versioned = resource + page.decode().split(resource, 1)[1].split('"', 1)[0]
            status, headers, _ = call(versioned, Cookie=first, **{'Accept-Encoding': 'gzip'})
            assert status == 200 and headers['Cache-Control'] == 'private, max-age=86400'
            assert headers['Content-Encoding'] == 'gzip'
            expect(200, resource, Cookie=first)
        expect(200, '/api/portfolio/snapshots?current=1', Cookie=first)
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
        for path in ('/api/stocks/initialize', '/api/maintenance/collections/run', '/api/ai/connect',
                     '/api/notes/settings/apply', '/api/aluminum-forecast/refresh-quotes'):
            expect(403, path, 'POST', '{}', **headers)
        expect(415, '/api/maintenance/restore/upload', 'POST', '{}', **headers)
        backup_session = json.loads(expect(200, '/api/maintenance/backups', Cookie=first)[1])['session_token']
        expect(400, '/api/maintenance/restore/upload', 'POST', b'not a valid SQLite backup', **{
            **headers, 'Content-Type': 'application/octet-stream', 'X-Local-Session': backup_session})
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
        restored_from = login(replacement)
        expect(200, '/api/notes', Cookie=restored_from)
        compose('exec', '-T', 'investment', 'python', '-c', '''
from stock_analysis.infrastructure.app_settings import AppSettings
from stock_analysis.infrastructure.storage import Database
db = Database(AppSettings().DATABASE_PATH)
candidate = Database(db.backup(db.path.parent / 'proxy-restore-fixture.sqlite3'))
with candidate.connection(write=True) as conn:
    conn.execute('CREATE TABLE synthetic_padding (data BLOB)')
    conn.execute('INSERT INTO synthetic_padding VALUES(zeroblob(9 * 1024 * 1024))')
    conn.execute('DROP TABLE synthetic_padding')
''')
        source = (root / 'data' / 'proxy-restore-fixture.sqlite3').read_bytes()
        assert len(source) > 8 * 1024**2
        restore_headers = {**headers, 'Cookie': restored_from, 'X-Local-Session': json.loads(expect(
            200, '/api/maintenance/backups', Cookie=restored_from)[1])['session_token']}
        upload = json.loads(expect(200, '/api/maintenance/restore/upload', 'POST', source, **{
            **restore_headers, 'Content-Type': 'application/octet-stream'})[1])
        preview = json.loads(expect(200, '/api/maintenance/restore/preview', 'POST',
                                    json.dumps({'upload': upload['upload']}), **restore_headers)[1])
        expect(202, '/api/maintenance/restore/confirm', 'POST',
               json.dumps({'token': preview['token'], 'confirm': '恢复'}), **restore_headers)
        ready()
        expect(401, '/api/maintenance/restore/status', Cookie=restored_from)
        state = json.loads(expect(200, '/api/maintenance/restore/status', Cookie=login(replacement))[1])
        assert state['phase'] == 'complete' and (root / 'data' / 'backups' / state['rollback_backup']).is_file()
        logs = compose('logs')
        assert not any(value in logs for value in (password, replacement, second, 'synthetic-private-note-file'))
        print('Passed: TLS and loopback, private paths, origin, body size and concurrency, local writes, '
              'freeze, two devices, logout, password rotation, streaming database restore and log redaction.', flush=True)
    finally:
        compose('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', required=True)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--openssl', default='openssl')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--live-checklist', action='store_const', const='live', dest='checklist',
                       help='Authorize once and perform two ChatGPT generations')
    modes.add_argument('--mock-checklist', action='store_const', const='mock', dest='checklist',
                       help='Verify Docker restart with a simulated OAuth refresh and model responses')
    parser.add_argument('--business-judgment', action='store_true',
                        help='Exercise business judgment instead of Checklist in the selected model test mode')
    parser.add_argument('--generation-attempts', type=int, choices=(1, 2), default=1,
                        help='Allow one additional generation after a transient stream failure during acceptance')
    args = parser.parse_args()
    if args.business_judgment and not args.checklist:
        parser.error('--business-judgment requires --mock-checklist or --live-checklist')
    with TemporaryDirectory(prefix='nas-p4-') as root:
        smoke(Path(root), args.image, args.port, args.openssl, checklist=args.checklist,
              generation_attempts=args.generation_attempts, business=args.business_judgment)
