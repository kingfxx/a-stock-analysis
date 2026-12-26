"""P5 acceptance with synthetic evidence, databases and optional Docker volumes."""
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
from time import monotonic, sleep
from urllib.parse import quote, urlencode
from uuid import uuid4

import pytest

from deploy.nas.tools import maintenance, migration, nas
from deploy.nas.tools.maintenance_docker import Compose
from deploy.nas.tools.migration_files import collision_check
from deploy.nas.tools.proxy_smoke import ADMIN_CLI
from stock_analysis.collection.collection import archive_source, begin_batch, finish_batch, read_source
from stock_analysis.collection.source_archive import build
from stock_analysis.domains.notes.investment_notes import InvestmentNotes
from stock_analysis.domains.research.reports.company_report_service import CompanyReportService
from stock_analysis.infrastructure.storage import Database, StorageError, SyncKey, SyncResult, instance_lock
from stock_analysis.maintenance.database_restore import RequestGate, RestoreManager


STAMP = '2026-09-30T01:00:00+00:00'
BACKUP = 'p5-point.sqlite3'


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


@pytest.fixture
def sample(tmp_path):
    data = tmp_path / 'windows' / 'data'
    notes = tmp_path / '外部笔记'
    db = Database(data / migration.DATABASE)
    db.initialize()
    instrument = db.ensure_instrument('600000', '合成公司')
    write(notes / 'sh600000_合成.md', '# 原始笔记\n'.encode())
    write(notes / '资料' / '附件.txt', b'synthetic attachment')
    write(notes / '.env', b'not packaged')
    write(data / 'notes-settings.json', json.dumps({'directory': str(notes)}).encode())
    write(data / 'ai-private' / 'tokens.json', b'not packaged')
    write(data / 'valuation' / 'runtime.lock', b'not packaged')
    write(data / 'valuation' / 'credentials.json', b'not packaged')
    write(data / 'valuation' / '600000.json', b'{"synthetic":true}')
    write(data / 'research_reports' / 'sh600000' / '2026-09-30' / 'report.html', b'<title>Synthetic</title>')
    evidence = write(data / 'verification' / 'samples' / 'evidence.json', b'{"source":"synthetic"}')
    write(data / 'verification' / 'samples' / 'unreferenced.json', b'not packaged')
    pdf = write(tmp_path / 'source.pdf', b'%PDF-1.4 synthetic formal report')
    service = CompanyReportService(db)
    report = service.import_report('600000', '2025-12-31', pdf)
    parse = write(service.resolve(report['relative_path']).parent / 'parse.jsonl', b'{"page":1}\n')
    receipt = b'{"ledger":"synthetic"}'
    receipt_sha = sha256(receipt).hexdigest()
    write(data / 'portfolio_sources' / (receipt_sha + '.json'), receipt)
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO stock_groups(name,position) VALUES ('合成分组',0)")
        conn.execute('INSERT INTO stock_group_members(group_id,instrument_id) VALUES (1,?)', (instrument,))
        conn.execute("INSERT INTO collection_schedules(schedule_id,task_key,enabled,timezone,local_time,updated_at) "
                     "VALUES ('rehearsal','indices',1,'Asia/Shanghai','00:00',?)", (STAMP,))
        conn.execute("INSERT INTO collection_schedule_slots(schedule_id,slot_key,status,started_at,updated_at) "
                     "VALUES ('rehearsal','2026-09-30','complete',?,?)", (STAMP, STAMP))
        conn.execute("INSERT INTO company_report_parses(document_id,parser_version,status,page_count,relative_path,quality_json,created_at) "
                     "VALUES (?,'p5','succeeded',1,?,'{}',?)", (report['id'], service._relative(parse), STAMP))
        conn.execute("INSERT INTO portfolio_accounts(broker,created_at) VALUES ('synthetic',?)", (STAMP,))
        conn.execute("INSERT INTO portfolio_ledger_entries(account_id,event_date,event_type,source_label,asset_type,code,name,"
                     "quantity,source_sha256,source_name,source_row,fingerprint,imported_at) "
                     "VALUES (1,'2026-09-30','buy','sample','stock','600000','合成公司',3,?,'sample.json',1,'p5',?)",
                     (receipt_sha, STAMP))
        conn.execute("INSERT INTO ai_analysis_snapshots(instrument_id,input_schema_version,calculation_version,"
                     "snapshot_hash,input_json,source_manifest_json,quality_json,captured_at) "
                     "VALUES (?,'p5','p5','p5','{}',?,'{}',?)",
                     (instrument, json.dumps({'file': 'data/verification/samples/evidence.json'}), STAMP))
        conn.execute("INSERT INTO ai_analysis_runs(id,instrument_id,snapshot_id,request_key,account_ref,model,"
                     "prompt_version,prompt_hash,prompt_json,output_schema_version,analysis_profile_json,status,verdict,"
                     "summary,result_json,created_at,completed_at) VALUES "
                     "('p5',?,1,'p5','synthetic','test','p5','p5','{}','p5','{}','succeeded','pass','synthetic','{}',?,?)",
                     (instrument, STAMP, STAMP))
    key = SyncKey(instrument, 'financial:income', 'synthetic', 'raw')
    run = db.start_sync(key, parser_version='p5', methodology_version='p5')
    day = '2025-12-31'
    db.complete_sync(run, SyncResult(1, day, day, day), lambda conn: db.upsert_financial_reports(
        conn, key, run, [{'period': day, 'raw_json': {'revenue': 13579}}]))
    key = SyncKey(instrument, 'valuation_legacy', 'synthetic', 'raw')
    run = db.start_sync(key, parser_version='p5', methodology_version='p5')

    def legacy(conn):
        old = r'X:\old\data\verification\samples\evidence.json'
        db.record_legacy_import(conn, key, run, old, sha256(evidence.read_bytes()).hexdigest(), 1)
        db.insert_legacy_valuation_snapshot(conn, key, run, old, '2025-12', 'p5', {'file': old})

    db.complete_sync(run, SyncResult(1, day, day, day), legacy)
    batch = begin_batch(db, 'p5', 'p5', 'synthetic')
    source_id = archive_source(db, batch, 'synthetic', 'p5', {'page': 1}, 1, raw=b'synthetic response', obtained_at=STAMP)
    archive_source(db, batch, 'synthetic', 'p5', {'page': 2}, 1, obtained_at=STAMP)
    finish_batch(db, batch, 'complete', 'complete')
    assert build(db, '2026-09', now=datetime(2026, 12, 1, tzinfo=timezone.utc))['archives']
    db.backup(data / 'backups' / BACKUP)
    return db, notes, source_id


def exported(sample, tmp_path):
    db, _, _ = sample
    bundle = tmp_path / 'bundle'
    result = migration.export_snapshot(db.path.parent, bundle, history=[BACKUP])
    return bundle, result


def volumes(root):
    return nas.Volumes(*(root / name for name in ('data', 'notes', 'config', 'secrets')))


def test_verified_export_and_stage_preserve_both_evidence_layers(sample, tmp_path):
    db, notes, source_id = sample
    bundle, result = exported(sample, tmp_path)
    manifest = result['manifest']
    pin = result['manifest_sha256']
    assert migration.verify_snapshot(bundle, pin) == result
    assert manifest['database']['physical_sources'] == manifest['database']['requests_without_body'] == 1
    assert {item['matched_by'] for item in manifest['legacy']} == {'path-and-hash', 'path'}
    assert not any('credential' in name or 'token' in name or 'unreferenced' in name or '.env' in name
                   for name in manifest['files'])
    assert manifest['database']['tables']['ai_analysis_runs'] == 1
    assert manifest['database']['tables']['portfolio_ledger_entries'] == 1
    output = tmp_path / 'nas'
    stage = migration.stage_snapshot(bundle, output, pin)
    with pytest.raises(ValueError, match='必须不存在'):
        migration.stage_snapshot(bundle, output, pin)
    with pytest.raises(RuntimeError, match='import-snapshot'):
        volumes(output).provision('import-sample')
    volumes(output).provision('import-snapshot')
    with pytest.raises(RuntimeError, match='禁止重复初始化'):
        volumes(output).provision('import-snapshot')
    assert (output / 'config' / 'instance-id').read_text() == stage['instance_id']
    assert (output / 'history' / BACKUP).is_file() and not (output / 'data' / 'backups').exists()
    copied = Database(output / 'data' / migration.DATABASE)
    assert read_source(copied, source_id)[0] == b'synthetic response'
    assert db.financial_reports(1, 'synthetic', 'income') == copied.financial_reports(1, 'synthetic', 'income')
    original_notes = InvestmentNotes(db.path.parent)
    copied_notes = InvestmentNotes(copied.path.parent, fixed_root=output / 'notes')
    assert original_notes.root() == notes
    assert original_notes.read('600000')['content'] == copied_notes.read('600000')['content']
    assert copied_notes.resource('资料/附件.txt')[0] == b'synthetic attachment'
    local = copied_notes.read('600000')
    with pytest.raises(ValueError, match='文件已在其他地方修改'):
        copied_notes.save(dict(code='600000', content='obsolete', version='old',
                               directory_version=local['directory_version']))


def test_migration_refuses_live_source_and_colliding_paths(sample, tmp_path):
    source, _, _ = sample
    target = tmp_path / 'bundle'
    with instance_lock(source.path), pytest.raises(StorageError, match='Another application'):
        migration.export_snapshot(source.path.parent, target)
    assert not target.exists()
    for names in (['notes/a/图.png', 'notes/A/附件.txt'], ['notes/CON.txt'], ['notes/../秘密.txt']):
        with pytest.raises(ValueError):
            collision_check(names)


def test_cli_export_verify_and_stage(sample, tmp_path):
    source, _, _ = sample
    bundle, output = tmp_path / 'cli-bundle', tmp_path / 'cli-nas'
    run = [sys.executable, '-m', 'deploy.nas.tools.migration']

    def invoke(*args):
        result = subprocess.run([*run, *map(str, args)], capture_output=True, check=True, timeout=45)
        return json.loads(result.stdout)

    exported = invoke('export', '--data', source.path.parent, '--output', bundle)
    assert invoke('verify', '--bundle', bundle) == exported
    staged = invoke('stage', '--bundle', bundle, '--output', output, '--manifest-sha256', exported['manifest_sha256'])
    assert staged['manifest_sha256'] == exported['manifest_sha256']
    assert not (output / 'data' / '.nas-volume').exists()


def test_damaged_bundle_and_changed_staging_never_register(sample, tmp_path):
    bundle, result = exported(sample, tmp_path)
    target = tmp_path / 'nas'
    pin = result['manifest_sha256']
    with pytest.raises(ValueError, match='SHA-256'):
        migration.stage_snapshot(bundle, target, 'a' * 64)
    attachment = bundle / 'notes' / '资料' / '附件.txt'
    original = attachment.read_bytes()
    attachment.unlink()
    with pytest.raises(ValueError, match='缺失'):
        migration.stage_snapshot(bundle, target, pin)
    write(attachment, b'damaged')
    with pytest.raises(ValueError, match='哈希'):
        migration.stage_snapshot(bundle, target, pin)
    write(attachment, original)
    assert not target.exists()
    migration.stage_snapshot(bundle, target, pin)
    write(target / 'notes' / '资料' / '附件.txt', b'damaged after copy')
    with pytest.raises(ValueError, match='哈希'):
        volumes(target).provision('import-snapshot')
    assert not (target / 'data' / '.nas-volume').exists()
    assert not (target / 'notes' / '.nas-volume').exists()


def test_historical_gap_needs_confirmation_but_current_archive_never_bypasses(sample, tmp_path):
    db, _, _ = sample
    (db.path.parent / 'verification' / 'samples' / 'evidence.json').unlink()
    bundle, result = exported(sample, tmp_path)
    pin = result['manifest_sha256']
    with pytest.raises(ValueError, match='历史来源缺件'):
        migration.stage_snapshot(bundle, tmp_path / 'nas', pin)
    migration.stage_snapshot(bundle, tmp_path / 'nas', pin, accept_legacy_gaps=True)
    volumes(tmp_path / 'nas').provision('import-snapshot')
    next((db.path.parent / 'collection_sources').rglob('*.zip')).unlink()
    with pytest.raises(ValueError, match='来源 ZIP 缺失'):
        migration.export_snapshot(db.path.parent, tmp_path / 'missing')
    assert not (tmp_path / 'missing').exists()


def test_minimal_keeps_facts_and_selected_evidence_and_records_exclusions(sample, tmp_path):
    source, _, source_id = sample
    data = source.path.parent
    archive_path = '2025-12-31/income/responses/fixture.json.gz'
    body = b'{"synthetic":"market-financial"}'
    archive = gzip.compress(body, mtime=0)
    write(data / 'market_financial_sources' / archive_path, archive)
    price_path = 'data/verification/samples/quarterly-fixture.json'
    price = write(data.parent / price_path, b'{"synthetic":"quarterly-price"}')
    write(data / 'industry_sources' / 'old.json', b'{}')
    with source.connection(write=True) as conn:
        conn.execute("INSERT INTO market_financial_batches(report_date,started_at,status,obtained_at) "
                     "VALUES ('2025-12-31',?,'complete',?)", (STAMP, STAMP))
        conn.execute("INSERT INTO market_financial_sources(batch_id,dataset,page_number,url,params_json,file_path,"
                     "content_hash,raw_bytes,stored_bytes,obtained_at,fields_json) "
                     "VALUES (1,'income',1,'https://example.test','{}',?,?,?,?,?,'[]')",
                     (archive_path, sha256(body).hexdigest(), len(body), len(archive), STAMP))
        conn.execute("INSERT INTO sw_imports(obtained_at,content_hash,source_manifest_json,status) "
                     "VALUES (?,'fixture','{}','complete')", (STAMP,))
        conn.execute("INSERT INTO market_price_batches(content_hash,member_import_id,start_period,end_period,started_at,status) "
                     "VALUES ('fixture',1,'2025-12-31','2025-12-31',?,'complete')", (STAMP,))
        conn.execute("INSERT INTO market_price_sources(batch_id,source,dataset,params_json,file_path,content_hash,obtained_at) "
                     "VALUES (1,'fixture','cn_stock_real_bar1d','{}',?,?,?)",
                     (price_path, sha256(price.read_bytes()).hexdigest(), STAMP))

    with pytest.raises(ValueError, match='精简模式不接受'):
        migration.export_snapshot(data, tmp_path / 'extra', mode='minimal', history=[BACKUP])
    full = migration.export_snapshot(data, tmp_path / 'full')['manifest']
    bundle = tmp_path / 'minimal'
    export = migration.export_snapshot(data, bundle, mode='minimal')
    manifest, pin = export['manifest'], export['manifest_sha256']
    assert manifest['format'] != full['format']
    assert manifest['database'] == full['database']
    assert {path.split('/')[1] for path in manifest['files'] if path.startswith('data/')} == {
        migration.DATABASE, 'collection_sources', 'company_reports', 'portfolio_sources', 'research_reports',
    }
    assert (bundle / 'notes' / '资料' / '附件.txt').read_bytes() == b'synthetic attachment'
    assert {row['matched_by'] for row in manifest['legacy']} == {'excluded'}
    assert {'market_financial_sources', 'market_price_sources'} <= {row['table'] for row in manifest['legacy']}
    assert migration.verify_snapshot(bundle, pin) == export

    output = tmp_path / 'nas'
    migration.stage_snapshot(bundle, output, pin)
    volumes(output).provision('import-snapshot')
    copied = Database(output / 'data' / migration.DATABASE)
    assert read_source(copied, source_id)[0] == b'synthetic response'
    with copied.connection() as conn:
        assert conn.execute('SELECT file_path FROM market_financial_sources').fetchone()[0] == archive_path
        assert conn.execute('SELECT file_path FROM market_price_sources').fetchone()[0] == price_path
    backup = maintenance.capture(output, tmp_path / 'minimal-backup')
    assert backup['manifest']['format'] == manifest['format']
    assert backup['manifest']['database'] == manifest['database']


def test_minimal_does_not_allow_missing_or_tampered_selected_files(sample, tmp_path):
    source, _, _ = sample
    data = source.path.parent
    bundle = tmp_path / 'minimal'
    result = migration.export_snapshot(data, bundle, mode='minimal')
    output = tmp_path / 'nas'
    migration.stage_snapshot(bundle, output, result['manifest_sha256'])
    write(output / 'notes' / '资料' / '附件.txt', b'changed')
    with pytest.raises(ValueError, match='哈希'):
        volumes(output).provision('import-snapshot')
    assert not (output / 'data' / '.nas-volume').exists()
    write(bundle / 'data' / 'valuation' / 'unexpected.json', b'{}')
    with pytest.raises(ValueError, match='清单外文件'):
        migration.verify_snapshot(bundle, result['manifest_sha256'])
    next((data / 'collection_sources').rglob('*.zip')).unlink()
    with pytest.raises(ValueError, match='来源 ZIP 缺失'):
        migration.export_snapshot(data, tmp_path / 'missing', mode='minimal')


@pytest.mark.skipif(not (os.environ.get('NAS_MINIMAL_IMAGE') and os.environ.get('NAS_MINIMAL_PORT')),
                    reason='requires an explicit local image and isolated port')
def test_docker_minimal_https_reads_survive_restart(sample, tmp_path):
    source, _, source_id = sample
    bundle, root, tls = tmp_path / 'minimal', tmp_path / 'nas', tmp_path / 'tls'
    tls.mkdir()
    exported = migration.export_snapshot(source.path.parent, bundle, mode='minimal')
    migration.stage_snapshot(bundle, root, exported['manifest_sha256'])
    host, port = 'investment.test', int(os.environ['NAS_MINIMAL_PORT'])
    if port in (8765, 8766):
        pytest.fail('Use an independent test port')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', port))
    subprocess.run([os.environ.get('NAS_MINIMAL_OPENSSL', 'openssl'), 'req', '-x509', '-newkey', 'rsa:2048',
                    '-nodes', '-days', '1', '-subj', f'/CN={host}', '-addext', f'subjectAltName=DNS:{host}',
                    '-keyout', str(tls / 'privkey.pem'), '-out', str(tls / 'fullchain.pem')],
                   capture_output=True, check=True, timeout=30)
    tls_context = ssl.create_default_context(cafile=str(tls / 'fullchain.pem'))
    origin = f'https://{host}:{port}'
    compose = Compose('nas-p5-minimal-' + uuid4().hex[:8], proxy=True)
    compose.env.update(NAS_ORIGIN=origin, NAS_HTTPS_PORT=str(port), NAS_TLS_ROOT=str(tls))
    image = compose.image(os.environ['NAS_MINIMAL_IMAGE'], require_pin=False)
    password = secrets.token_urlsafe(24)

    def request(path, *, cookie=None, body=None, expected=200):
        headers = {'Host': f'{host}:{port}'}
        if cookie:
            headers['Cookie'] = cookie
        if body is not None:
            headers.update({'Origin': origin, 'Content-Type': 'application/x-www-form-urlencoded'})
        client = HTTPSConnection(host, port, context=tls_context, timeout=10)
        client._create_connection = lambda _, *options: socket.create_connection(('127.0.0.1', port), *options)
        try:
            client.request('GET' if body is None else 'POST', path, body, headers)
            response = client.getresponse()
            assert response.status == expected, (path, response.status)
            content = response.read()
            return response.getheader('Set-Cookie'), content
        finally:
            client.close()

    def readings():
        cookie, _ = request('/nas/login', body=urlencode({'password': password}), expected=303)
        token = cookie.split(';', 1)[0]
        stock = request('/?code=600000', cookie=token)[1]
        assert '合成公司'.encode() in stock
        group = request('/api/stock-groups', cookie=token)[1]
        assert '合成分组'.encode() in group
        trades = json.loads(request('/api/portfolio/history', cookie=token)[1])
        assert float(trades['entries'][0]['quantity']) == 3
        note = json.loads(request('/api/notes/document?code=600000', cookie=token)[1])
        assert note['exists'] and '# 原始笔记' in note['content']
        attachment = request('/api/notes/resource?path='+quote('资料/附件.txt'), cookie=token)[1]
        assert attachment == b'synthetic attachment'
        reports = json.loads(request('/api/research-reports?code=600000', cookie=token)[1])
        saved = request(reports['reports'][0]['url'], cookie=token)[1]
        assert b'<title>Synthetic</title>' in saved
        checklist = json.loads(request('/api/analysis?code=600000', cookie=token)[1])
        assert checklist['read_only'] and checklist['company_reports'][0]['state'] == 'unparsed'
        return token, (group, trades, note['content'], note['version'], attachment, saved, checklist)

    try:
        compose.register_restore(root, image)
        auth = subprocess.run([*compose.base, 'run', '--pull', 'never', '--no-deps', '--rm', '-T',
                               '--entrypoint', 'python', 'investment', '-c', ADMIN_CLI, 'auth-init'],
                              env=dict(compose.env, NAS_ROOT=str(root), NAS_IMAGE=image),
                              input=password.encode(), capture_output=True, timeout=60)
        assert auth.returncode == 0, auth.stderr
        compose.compose(root, image, 'up', '--pull', 'never', '-d')
        compose.wait(root, image, 'ready')
        assert compose.compose(root, image, 'port', 'proxy', '8443') == f'127.0.0.1:{port}'
        request('/api/notes', expected=401)
        token, before = readings()
        compose.compose(root, image, 'restart', 'investment', timeout=90)
        compose.wait(root, image, 'ready')
        request('/api/notes', cookie=token, expected=401)
        assert readings()[1] == before
        copied = Database(root / 'data' / migration.DATABASE)
        assert read_source(copied, source_id)[0] == b'synthetic response'
        assert not (root / 'data' / 'verification').exists()
        with copied.connection() as conn:
            assert conn.execute('SELECT count(*) FROM collection_schedule_slots').fetchone()[0] == 1
            assert conn.execute('SELECT count(*) FROM ai_analysis_runs').fetchone()[0] == 1
    finally:
        compose.compose(root, image, 'down', '--volumes', '--remove-orphans', timeout=80)


def restore_point(db, filename):
    manager = RestoreManager(db)
    preview = manager.prepare({'backup': filename})
    gate = RequestGate()
    assert gate.enter()
    manager.schedule({'token': preview['token'], 'confirm': '恢复'}, gate)
    gate.leave()
    with instance_lock(db.path):
        assert manager.execute()['phase'] == 'complete'


def group_name(db):
    with db.connection() as conn:
        return conn.execute('SELECT name FROM stock_groups').fetchone()[0]


@pytest.mark.skipif(not os.environ.get('NAS_MIGRATION_IMAGE'), reason='requires the explicit local P5 image')
def test_docker_import_restart_and_independent_backups(sample, tmp_path):
    db, original_notes, source_id = sample
    bundle, result = exported(sample, tmp_path)
    root = tmp_path / 'nas'
    migration.stage_snapshot(bundle, root, result['manifest_sha256'])
    nas_dir = Path(migration.__file__).resolve().parents[1]
    project = 'nas-p5-' + uuid4().hex[:10]
    command = ['docker', 'compose', '-p', project, '-f', str(nas_dir / 'test' / 'compose.yaml')]
    env = dict(os.environ, NAS_IMAGE=os.environ['NAS_MIGRATION_IMAGE'], NAS_ROOT=str(root),
               NAS_UID='65532', NAS_GID='65532', COMPOSE_DISABLE_ENV_FILE='1', COMPOSE_ANSI='never')

    def compose(*args, reject=None):
        result = subprocess.run([*command, *args], env=env, capture_output=True, timeout=90)
        output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
        assert (reject in output and result.returncode != 0) if reject else result.returncode == 0, output
        return result.stdout.decode('utf-8')

    def ready():
        deadline = monotonic() + 50
        while monotonic() < deadline:
            try:
                if compose('exec', '-T', 'investment', 'python', '/app/nas.py', 'ready').strip() == 'ok':
                    return
            except AssertionError:
                sleep(.5)
        pytest.fail('NAS 未就绪：' + compose('logs', '--tail', '15'))

    provision = ('run', '--pull', 'never', '--rm', '-T', 'investment', 'import-snapshot')
    imported = Database(root / 'data' / migration.DATABASE)
    try:
        compose(*provision)
        compose(*provision, reject='禁止重复初始化')
        compose('up', '--pull', 'never', '-d')
        ready()
        compose('exec', '-T', 'investment', 'python', '-c',
                'import requests; assert requests.get("http://127.0.0.1:8765", timeout=3).status_code == 503')
        compose('exec', '-T', 'investment', 'python', '-c',
                'from stock_analysis.infrastructure.storage import Database; from pathlib import Path; '
                'db=Database(); db.backup(db.path.parent / "backups" / "nas-before.sqlite3"); '
                'Path("/notes/sh600000_合成.md").write_text("NAS"); '
                'conn=db._open("rw"); conn.execute("UPDATE stock_groups SET name=\'NAS\'"); conn.commit(); conn.close()')
        with db.connection(write=True) as conn:
            conn.execute("UPDATE stock_groups SET name='Windows'")
        (original_notes / 'sh600000_合成.md').write_text('Windows', encoding='utf-8')
        assert group_name(imported) == 'NAS' and group_name(db) == 'Windows'
        (root / 'notes' / '资料' / '附件.txt').unlink()
        assert (original_notes / '资料' / '附件.txt').read_bytes() == b'synthetic attachment'
        compose('restart', 'investment')
        ready()
        assert group_name(imported) == 'NAS' and read_source(imported, source_id)[0] == b'synthetic response'
        with imported.connection() as conn:
            assert conn.execute('SELECT count(*) FROM collection_schedule_slots').fetchone()[0] == 1
            assert conn.execute('SELECT count(*) FROM legacy_imports').fetchone()[0] == 1
        restore_point(db, BACKUP)
        assert group_name(db) == '合成分组' and group_name(imported) == 'NAS'
        compose('stop', 'investment')
        restore_point(imported, 'nas-before.sqlite3')
        assert group_name(imported) == '合成分组' and group_name(db) == '合成分组'
        assert (root / 'notes' / 'sh600000_合成.md').read_text() == 'NAS'
        assert (original_notes / 'sh600000_合成.md').read_text() == 'Windows'
        compose('up', '--pull', 'never', '-d')
        ready()
    finally:
        compose('down', '--volumes', '--remove-orphans')
