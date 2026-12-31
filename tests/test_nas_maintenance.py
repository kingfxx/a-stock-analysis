"""Synthetic P7 acceptance through real, network-disabled Compose containers."""
import json
import os
from pathlib import Path
import shutil
from subprocess import run
from sys import executable
from uuid import uuid4

import pytest

from deploy.nas.tools import migration
from deploy.nas.tools.maintenance import Maintenance
from deploy.nas.tools.maintenance_docker import Compose
from stock_analysis.collection.collection import read_source
from stock_analysis.infrastructure.storage import Database, MIGRATIONS
from test_nas_migration import group_name, sample


BASE = os.environ.get('NAS_P7_BASE')
pytestmark = pytest.mark.skipif(not BASE, reason='requires an explicit cached Docker base for P7')
NOTE = 'sh600000_合成.md'
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def images(tmp_path_factory):
    compose = Compose('nas-p7-images')
    assert BASE and BASE.startswith('investment-local:')
    compose.image(BASE, require_pin=False)
    folder = tmp_path_factory.mktemp('p7-image')
    paths = {
        'deploy/nas/tools/nas.py': 'nas.py',
        'deploy/nas/tools/control_socket.py': 'control_socket.py',
        'deploy/nas/tools/migration.py': 'migration.py',
        'stock_analysis/container_control.py': 'stock_analysis/container_control.py',
        'stock_analysis/runtime.py': 'stock_analysis/runtime.py',
        'stock_analysis/infrastructure/startup_timing.py': 'stock_analysis/infrastructure/startup_timing.py',
        'stock_analysis/infrastructure/storage.py': 'stock_analysis/infrastructure/storage.py',
        'stock_analysis/maintenance/nas_upgrade.py': 'stock_analysis/maintenance/nas_upgrade.py',
        'stock_analysis/maintenance/runtime_activity.py': 'stock_analysis/maintenance/runtime_activity.py',
    }
    instructions = []
    for local, remote in paths.items():
        name = Path(local).name
        shutil.copyfile(ROOT / local, folder / name)
        instructions.append(f'COPY {name} /app/{remote}')
    tags = {}

    def build(name, base, lines):
        dockerfile = folder / 'Dockerfile'
        dockerfile.write_text('\n'.join([f'FROM {base}', *lines, f'LABEL investment.p7.test={name}']) + '\n')
        tag = 'investment-local:p7-' + name
        compose.run([*compose.docker, 'build', '--network', 'none', '--pull=false', '-t', tag, str(folder)],
                    timeout=90)
        tags[name] = compose.image(tag, require_pin=False)

    build('baseline', BASE, instructions)
    build('rehearsal', 'investment-local:p7-baseline', [])
    runtime = (folder / 'nas.py').read_text(encoding='utf-8')
    (folder / 'failed.py').write_text(runtime.replace('        run(volumes)', '        raise RuntimeError("synthetic startup failure")'),
                                      encoding='utf-8')
    build('failed-start', 'investment-local:p7-baseline', ['COPY failed.py /app/nas.py'])
    (folder / 'failed.py').write_text(runtime.replace('        Database().check()',
                                                      '        raise RuntimeError("synthetic post-migration validation failure")'),
                                      encoding='utf-8')
    storage = (ROOT / 'stock_analysis/infrastructure/storage.py').read_text(encoding='utf-8')
    version, last = MIGRATIONS[-1]
    migration_name = f'{version + 1:03d}_p7_test.sql'
    tail = f'({version}, "{last}"))'
    assert storage.count(tail) == 1
    (folder / 'storage.py').write_text(storage.replace(tail, f'{tail[:-1]}, ({version + 1}, "{migration_name}"))'),
                                      encoding='utf-8')
    (folder / migration_name).write_text('CREATE TABLE p7_test_migration (id INTEGER PRIMARY KEY);\n')
    migration_copy = f'COPY {migration_name} /app/stock_analysis/infrastructure/migrations/{migration_name}'
    build('failed-migration', 'investment-local:p7-baseline', [
        'COPY failed.py /app/nas.py', 'COPY storage.py /app/stock_analysis/infrastructure/storage.py',
        migration_copy,
    ])
    build('migration', 'investment-local:p7-baseline', [
        'COPY storage.py /app/stock_analysis/infrastructure/storage.py',
        migration_copy,
    ])
    yield tags
    compose.run([*compose.docker, 'image', 'rm', 'investment-local:p7-failed-start',
                 'investment-local:p7-failed-migration', 'investment-local:p7-migration'], optional=True)


@pytest.fixture
def project(sample, tmp_path, images, request):
    source, _, source_id = sample
    bundle = tmp_path / 'initial'
    info = migration.export_snapshot(source.path.parent, bundle)
    root = tmp_path / 'nas'
    migration.stage_snapshot(bundle, root, info['manifest_sha256'])
    proxy = getattr(request, 'param', False)
    compose = Compose('nas-p7-' + uuid4().hex[:10], timeout=22, proxy=proxy)
    if proxy:
        compose.env.update(NAS_ORIGIN='https://investment.test', NAS_TLS_ROOT=str(tmp_path))
    old = images['baseline']
    compose.register_restore(root, old)
    try:
        if proxy:
            compose.compose(root, old, 'run', '--pull', 'never', '--no-deps', '--rm', '-T', '--entrypoint',
                            'python', 'investment', '-c',
                            'from pathlib import Path; from stock_analysis.infrastructure.nas_auth import provision; '
                            'provision(Path("/var/lib/investment-auth"), Path("/config/instance-id").read_text().strip(), '
                            '"synthetic-p7-test-password")')
        compose.start(root, old)
        compose.wait(root, old, 'ready')
        yield Maintenance(compose, root, tmp_path / 'work'), source_id
    finally:
        compose.compose(root, old, 'down', '--remove-orphans', '--volumes', timeout=80)


def ledger(db):
    with db.connection() as conn:
        return list(row[0] for row in conn.execute('SELECT fingerprint FROM portfolio_ledger_entries ORDER BY id'))


@pytest.mark.parametrize('candidate', ['rehearsal', 'migration'])
def test_p9_update_with_isolated_engine(project, images, candidate, tmp_path):
    """Real control, SQLite, Compose and journal. Substitute only the DSM/registry edges."""
    from deploy.nas.tools.synology import Update
    from deploy.nas.tools.synology_docker import Synology

    operator, _ = project
    docker = operator.compose
    docker.root = operator.root
    docker.template = docker.templates[0]
    docker.env_file = tmp_path / '.env'
    docker.env_file.touch()
    docker.reference = images['baseline']
    docker.plan = Synology.plan.__get__(docker)
    docker.persist = Synology.persist.__get__(docker)
    docker.retain = lambda image: None  # fixture already retains both images
    docker.pull = lambda: (images[candidate], images[candidate])
    docker.verify = lambda image: docker.wait(operator.root, image, 'ready')
    work = tmp_path / 'journal'
    work.mkdir()
    update = Update(docker, work)
    assert update.upgrade() == '升级完成'
    assert update.state['phase'] == 'released'
    assert docker.reference == images[candidate]
    assert not update.marker.exists()
    backups = list((operator.root / 'data' / 'backups').glob('pre-migration-*.sqlite3'))
    assert len(backups) == int(candidate == 'migration')
    if backups:
        assert Database(backups[0]).check()['schema_version'] == MIGRATIONS[-1][0]
        assert update.state['backup'] == backups[0].name
    else:
        assert update.state['backup'] == 'skipped'
    assert not list(work.rglob('snapshot'))


@pytest.mark.parametrize('mode', ['sandbox', 'compat'])
def test_synology_xueqiu_template(tmp_path, mode):
    from deploy.nas.tools.compose_update import preflight
    from deploy.nas.tools.synology_docker import Synology

    nas = ROOT / 'deploy/nas'
    (tmp_path / 'test').mkdir()
    for name in ('compose.xueqiu.yaml', 'compose.xueqiu-compat.yaml'):
        shutil.copyfile(nas / 'synology' / name, tmp_path / name)
    shutil.copyfile(nas / 'test/xueqiu-seccomp.json', tmp_path / 'test/xueqiu-seccomp.json')
    root = tmp_path / 'instance'
    (root / 'secrets/xueqiu').mkdir(parents=True)
    (tmp_path / '.env').write_text(f'NAS_ROOT={root.as_posix()}\nNAS_ORIGIN=https://investment.test\n')
    original = (nas / 'synology/compose.synology.yaml').read_text()
    (tmp_path / 'compose.yaml').write_text(original)
    docker = Synology(tmp_path)
    overlay = (nas / 'synology/compose.xueqiu.yaml').read_text()
    policy = tmp_path / 'test/xueqiu-seccomp.json'
    candidate = original.replace('    environment:', '    environment:\n      INVESTMENT_XUEQIU: "1"', 1)
    if mode == 'sandbox':
        candidate = candidate.replace('    stop_grace_period:', f'      - seccomp={policy}\n    stop_grace_period:', 1)
    else:
        candidate = candidate.replace('      INVESTMENT_XUEQIU: "1"',
                                      '      INVESTMENT_XUEQIU: "1"\n      INVESTMENT_XUEQIU_CHROMIUM_MODE: compat')
    candidate = candidate.replace('    healthcheck:', overlay.split('    volumes:\n')[1] + '    healthcheck:', 1)
    path = tmp_path / 'compose.next.yaml'
    path.write_text(candidate)
    assert preflight(docker, 'investment-local:next')['activate']
    path.write_text(candidate.replace(f'seccomp={policy}', 'seccomp=unconfined') if mode == 'sandbox' else
                    candidate.replace('    stop_grace_period:', '      - seccomp=unconfined\n    stop_grace_period:', 1))
    with pytest.raises(ValueError, match='未授权'):
        preflight(docker, 'investment-local:next')


@pytest.mark.parametrize('mode', ['upgrade', 'rollback', 'same', 'migration-created'])
def test_staged_compose(project, images, tmp_path, mode):
    from deploy.nas.tools.synology import Update
    from deploy.nas.tools.synology_docker import Synology

    operator, _ = project
    docker = operator.compose
    docker.root = operator.root
    old = docker.reference = images['baseline']
    target = {'same': old, 'migration-created': images['migration']}.get(mode, images['rehearsal'])
    docker.template = tmp_path / 'compose.yaml'
    original = docker.templates[0].read_bytes()
    docker.template.write_bytes(original)
    docker.base[-1] = str(docker.template)
    docker.env_file = tmp_path / '.env'
    docker.env_file.touch()
    docker.env.update(NAS_ROOT=str(operator.root), NAS_IMAGE=old)
    docker.plan = Synology.plan.__get__(docker)
    docker.persist = Synology.persist.__get__(docker)
    docker.retain = lambda image: None
    docker.pull = lambda: (target, target)
    docker.verify = lambda image: docker.wait(operator.root, image, 'ready')
    work = tmp_path / 'journal'
    work.mkdir()
    update = Update(docker, work)
    staged = tmp_path / 'compose.next.yaml'
    staged.write_bytes(original.replace(b'read_only: true', b'read_only: false'))
    assert '手动' in update.upgrade(scheduled=True)
    with pytest.raises(ValueError, match='未授权'):
        update.upgrade(check=True)
    candidate = original.replace(b'10m', b'12m')
    staged.write_bytes(candidate)
    migrating = mode == 'migration-created'
    assert update.upgrade(check=True) == ('仅预检，未冻结。迁移需手动更新' if migrating else '预检通过')
    assert not update.latest.exists()
    failed = mode == 'rollback' or migrating
    if migrating:
        start = docker.start

        def fail_after_create(root, image):
            if image == target:
                docker.compose(root, image, 'create', '--force-recreate', 'investment')
                assert docker.inspect_container(root, image)['State']['Status'] == 'created'
                raise RuntimeError('failed before container start')
            start(root, image)

        docker.start = fail_after_create
        with pytest.raises(RuntimeError, match='failed before container start'):
            update.upgrade()
        assert update.state['backup'] == 'candidate-never-started'
        assert Database(operator.root / 'data' / 'stock_analysis.sqlite3').applied_migrations() == MIGRATIONS[-1][0]
    elif failed:
        wait = docker.wait

        def fail_after_start(root, image, status):
            wait(root, image, status)
            if image == target and status == 'prepared':
                assert docker.template.read_bytes() == candidate
                raise RuntimeError('synthetic failure')

        docker.wait = fail_after_start
        with pytest.raises(RuntimeError, match='synthetic failure'):
            update.upgrade()
        assert docker.env_file.read_bytes() == b''
    else:
        assert update.upgrade() == '升级完成'
    expected = old if failed else target
    assert update.state['phase'] == ('rolled-back' if failed else 'released')
    assert docker.reference == expected
    assert not update.marker.exists()
    assert staged.exists() == failed
    assert docker.template.read_bytes() == (original if failed else candidate)
    assert (work / (update.state['run'] + '.compose.yaml')).read_bytes() == original
    item = update.current(expected)
    assert item['HostConfig']['LogConfig']['Config']['max-size'] == ('10m' if failed else '12m')
    assert docker.control(operator.root, expected, 'ready') == 'ok'


def test_success_and_published_writes_block_rollback(project, images, tmp_path):
    operator, source_id = project
    root, compose = operator.root, operator.compose
    with operator.locked():
        record = operator.upgrade(images['rehearsal'])
    assert record['phase'] == 'released' and record['write_intent']
    before_write = compose.inspect_container(root, record['target'])
    assert before_write['Image'] == record['target']
    synthetic_write = """
from pathlib import Path
from stock_analysis.infrastructure.storage import Database
with Database().connection(write=True) as connection:
    connection.execute("UPDATE stock_groups SET name='updated after release'")
    connection.execute(
        "INSERT INTO portfolio_ledger_entries(account_id,event_date,event_type,source_label,asset_type,code,name,"
        "quantity,source_sha256,source_name,source_row,fingerprint,imported_at) "
        "SELECT account_id,'2026-10-01',event_type,source_label,asset_type,code,name,quantity,source_sha256,"
        "source_name,source_row+1,'new-after-upgrade',imported_at FROM portfolio_ledger_entries WHERE fingerprint='p5'"
    )
Path('/notes').joinpath(next(path.name for path in Path('/notes').glob('*.md'))).write_text('new note after upgrade')
"""
    compose.compose(root, record['target'], 'exec', '-T', 'investment', 'python', '-c', synthetic_write)
    action = [executable, '-X', 'utf8', '-m', 'deploy.nas.tools.maintenance', 'rollback', '--project', compose.project,
              '--root', str(root), '--work', str(operator.work)]
    result = run(action, cwd=ROOT, capture_output=True, timeout=30)
    assert result.returncode == 1 and '拒绝自动回退'.encode() in result.stderr
    current = Database(root / 'data' / migration.DATABASE)
    assert ledger(current) == ['p5', 'new-after-upgrade']
    assert group_name(current) == 'updated after release'
    assert (root / 'notes' / NOTE).read_text() == 'new note after upgrade'
    assert compose.inspect_container(root, record['target'])['Id'] == before_write['Id']

    restored = tmp_path / 'offline-recovery'
    command = [executable, '-m', 'deploy.nas.tools.maintenance', 'restore', '--bundle', record['backup'],
               '--output', str(restored), '--manifest-sha256', record['backup_sha256']]
    assert run(command, cwd=ROOT, capture_output=True, timeout=30).returncode == 0
    assert run(command, cwd=ROOT, capture_output=True, timeout=30).returncode == 1
    lab = Compose('nas-p7-restore-' + uuid4().hex[:8])
    try:
        lab.register_restore(restored, record['old'])
        lab.start(restored, record['old'])
        lab.wait(restored, record['old'], 'ready')
        snapshot = Database(restored / 'data' / migration.DATABASE)
        assert ledger(snapshot) == ['p5']
        assert group_name(snapshot) == '合成分组'
        assert read_source(snapshot, source_id)[0] == b'synthetic response'
        assert (restored / 'notes' / '资料' / '附件.txt').read_bytes() == b'synthetic attachment'
        assert next((restored / 'data' / 'company_reports').rglob('report.pdf')).read_bytes().startswith(b'%PDF-1.4')
        assert ledger(current) == ['p5', 'new-after-upgrade']
    finally:
        lab.compose(restored, record['old'], 'down', '--remove-orphans', timeout=80)


@pytest.mark.parametrize('candidate', ['failed-start', 'failed-migration'])
def test_candidate_failure_recovers_without_overwriting_failed_root(project, images, candidate):
    operator, source_id = project
    with operator.locked(), pytest.raises(RuntimeError, match='已回退'):
        operator.upgrade(images[candidate])
    record = operator.active()
    assert record['phase'] == 'rolled-back'
    active = Path(record['active_root'])
    original = operator.root / 'data' / migration.DATABASE
    if candidate == 'failed-migration':
        assert active != operator.root
        import sqlite3
        with sqlite3.connect(original) as conn:
            assert conn.execute('PRAGMA user_version').fetchone()[0] == MIGRATIONS[-1][0] + 1
            assert conn.execute('SELECT count(*) FROM p7_test_migration').fetchone()[0] == 0
        assert (operator.root / 'config' / '.nas-release-hold').is_file()
    else:
        assert active == operator.root
    restored = Database(active / 'data' / migration.DATABASE)
    assert restored.check()['schema_version'] == MIGRATIONS[-1][0]
    assert read_source(restored, source_id)[0] == b'synthetic response'
    assert ledger(restored) == ['p5']
    assert not (active / 'config' / '.nas-release-hold').exists()
    assert operator.compose.inspect_container(active, record['old'])['Image'] == record['old']
    operator.compose.wait(active, record['old'], 'ready')


@pytest.mark.parametrize('project', [True], indirect=True)
def test_admission_intent_blocks_rollback_after_interrupted_host_command(project, images, monkeypatch):
    operator, _ = project
    unhold = operator.unhold

    def interrupt(*args):
        raise OSError('synthetic interruption before removing the hold')

    monkeypatch.setattr(operator, 'unhold', interrupt)
    with operator.locked(), pytest.raises(OSError, match='synthetic interruption'):
        operator.upgrade(images['rehearsal'])
    record = operator.active()
    assert record['phase'] == 'admitting' and record['write_intent']
    assert operator.compose.control(operator.root, record['target'], 'prepared') == 'ok'
    with pytest.raises(ValueError, match='拒绝自动回退'):
        operator.rollback(record)
    with pytest.raises(RuntimeError, match='release-held'):
        operator.compose.control(operator.root, record['target'], 'resume')
    operator.compose.compose(operator.root, record['target'], 'restart', 'investment', timeout=90)
    operator.compose.wait(operator.root, record['target'], 'prepared')
    probe = """
from http.client import HTTPConnection
import socket
import sys

def call(method, route, body=None, **headers):
    host = 'investment.test'
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect('/var/lib/investment-proxy/http.sock')
        client = HTTPConnection(host, timeout=3)
        client.sock = sock
        forwarded = {'Host': host, 'X-Forwarded-Host': host, 'X-Forwarded-Proto': 'https'}
        client.request(method, route, body, forwarded | headers)
        response = client.getresponse()
        cookie = response.getheader('Set-Cookie')
        response.read()
        return response.status, cookie

if sys.argv[1] == 'held':
    assert call('GET', '/nas/login')[0] == 503
else:
    assert call('GET', '/nas/login')[0] == 200
    status, cookie = call('POST', '/nas/login', 'password=synthetic-p7-test-password',
                          **{'Origin': 'https://investment.test', 'Content-Type': 'application/x-www-form-urlencoded'})
    assert status == 303 and cookie
    assert call('GET', '/api/stock-groups', Cookie=cookie.split(';', 1)[0])[0] == 200
"""
    def check_http(state):
        operator.compose.compose(operator.root, record['target'], 'exec', '-T', 'investment',
                                 'python', '-c', probe, state)

    check_http('held')
    monkeypatch.setattr(operator, 'unhold', unhold)
    with operator.locked():
        assert operator.finish(operator.active())['phase'] == 'released'
    check_http('running')


def test_busy_instance_delays_upgrade_and_allows_later_standalone_backup(project, images):
    operator, source_id = project
    old, root, compose = images['baseline'], operator.root, operator.compose
    original = compose.inspect_container(root, old)['Id']
    db = Database(root / 'data' / migration.DATABASE)
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(operation_id,status,started_at) "
                     "VALUES ('synthetic-busy','running','2026-12-23')")
    with operator.locked(), pytest.raises(RuntimeError, match='collection'):
        operator.upgrade(images['rehearsal'])
    assert operator.active()['phase'] == 'aborted'
    assert compose.inspect_container(root, old)['Id'] == original
    assert compose.control(root, old, 'ready') == 'ok'
    with db.connection(write=True) as conn:
        conn.execute("UPDATE collection_operations SET status='complete' WHERE operation_id='synthetic-busy'")
    with operator.locked():
        backup = operator.backup()
    assert backup['phase'] == 'backed-up'
    assert compose.inspect_container(root, old)['Image'] == old
    snapshot = Database(Path(backup['backup']) / 'data' / migration.DATABASE)
    assert read_source(snapshot, source_id)[0] == b'synthetic response'
    assert ledger(snapshot) == ['p5']
