"""Upgrade protocol and failure handling with no real Docker socket or business files."""
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deploy.nas.tools.synology import Update, classify
from deploy.nas.tools.synology_docker import Synology, set_reference


@pytest.mark.parametrize('success,exit_code', [(True, 0), (False, 0), (True, 137)])
def test_dsm_stop(success, exit_code):
    adapter = Synology.__new__(Synology)
    adapter.check_stop = Mock()
    item = dict(Id='app', Image='old', State=dict(Running=True))
    adapter.inspect_container = Mock(side_effect=[item, dict(item, State=dict(Status='exited', ExitCode=exit_code))])
    adapter.run = Mock(return_value='[Line 295] param={}\n' + json.dumps(
        dict(success=success, data=dict(name='investment-app'))))
    if success and not exit_code:
        adapter.stop(None, 'old')
    else:
        with pytest.raises(RuntimeError):
            adapter.stop(None, 'old')
    adapter.run.assert_called_once_with([adapter.api, '--exec', 'api=SYNO.Docker.Container',
                                         'version=1', 'method=stop', 'name="investment-app"'], timeout=330)


@pytest.mark.parametrize('response', ['', 'invalid', '{"success":true,"data":null}', '{"success":false}'])
def test_dsm_incomplete_receipt_requires_same_clean_exit(response):
    adapter = Synology.__new__(Synology)
    adapter.check_stop = Mock()
    adapter.run = Mock(return_value=response)
    adapter.progress = Mock()
    item = dict(Id='app', Image='old', State=dict(Running=True, StartedAt='start'))
    state = dict(Status='exited', Running=False, Restarting=False, Dead=False, OOMKilled=False,
                 Pid=0, Error='', StartedAt='start', ExitCode=0, Health={'Status':'unhealthy'})
    stopped = dict(item, State=state)
    adapter.inspect_container = Mock(side_effect=[item, stopped])
    adapter.stop(None, 'old')
    adapter.run.assert_called_once()
    adapter.progress.assert_called_once()
    for change in (dict(Running=True), dict(Restarting=True), dict(Dead=True), dict(OOMKilled=True),
                   dict(Pid=1), dict(Error='failed'), dict(StartedAt='new'), dict(ExitCode=137)):
        adapter.inspect_container = Mock(side_effect=[item, dict(stopped, State={**state, **change})])
        with pytest.raises(RuntimeError):
            adapter.stop(None, 'old')
    for other in (None, dict(stopped, Id='other'), dict(stopped, Image='new')):
        adapter.inspect_container = Mock(side_effect=[item, other])
        with pytest.raises(RuntimeError):
            adapter.stop(None, 'old')
    adapter.run.return_value = '{"success":true,"data":{"name":"other"}}'
    adapter.inspect_container = Mock(side_effect=[item, stopped])
    with pytest.raises(RuntimeError, match='其他容器'):
        adapter.stop(None, 'old')


def test_frozen_upgrade_recovers_stopped_original(upgrade):
    docker = upgrade.docker
    docker.stop.side_effect = RuntimeError('no confirmation')
    with pytest.raises(RuntimeError, match='no confirmation'):
        upgrade.upgrade()
    assert upgrade.state['phase'] == 'frozen'
    docker.inspect_container.return_value['State'] = dict(Running=False, Status='exited', ExitCode=0)
    docker.start_original.side_effect = lambda *_: docker.inspect_container.return_value['State'].update(Running=True)
    upgrade.recover()
    docker.check_exit.assert_called_once()
    docker.start_original.assert_called_once_with('old', 'app')
    docker.verify.assert_called_once_with('old')
    assert upgrade.state['phase'] == 'released'
    assert not upgrade.marker.exists()


def test_safe_restart(upgrade):
    docker = upgrade.docker
    assert '重启完成' in upgrade.upgrade(restart=True)
    docker.stop.assert_called_once_with(upgrade.root, 'old')
    docker.start_original.assert_called_once_with('old', 'app')
    assert docker.compose.call_args.args[-1] == 'check'
    saved = json.loads(upgrade.latest.read_bytes())
    assert saved['timings'][-1]['stage'] == 'released'
    assert saved['elapsed_seconds'] >= 0
    assert all(t['seconds'] >= 0 for t in saved['timings'])
    docker.verify.assert_called_once_with('old')
    for action in (docker.pull, docker.retain, docker.start, docker.persist):
        action.assert_not_called()
    assert upgrade.state['phase'] == 'released' and upgrade.state['backup'] == 'skipped'


def test_restart_busy(upgrade):
    upgrade.docker.control.side_effect = ['ok', '{"protocol":2,"status":"busy","reason":"collection"}']
    assert '暂缓重启' in upgrade.upgrade(restart=True)
    upgrade.docker.stop.assert_not_called()


def test_restart_interrupted(upgrade):
    docker = upgrade.docker
    docker.start_original.side_effect = [RuntimeError('interrupted'), None]
    with pytest.raises(RuntimeError, match='interrupted'):
        upgrade.upgrade(restart=True)
    assert upgrade.marker.exists()
    upgrade.recover()
    docker.stop.assert_called_once()
    assert docker.compose.call_args.args[-1] == 'release-check'
    assert upgrade.state['phase'] == 'released'
from stock_analysis.infrastructure import storage
from stock_analysis.maintenance.nas_upgrade import prepare, release_info, inspect_database


def test_history_binding_and_sql_only_conversion(tmp_path, monkeypatch):
    db = storage.Database(tmp_path / 'test.sqlite3')
    db.initialize()
    info = release_info()
    assert classify(info, info, inspect_database(db)) == 'ordinary'
    for change in (dict(compatible_start=False), dict(external_files=True), dict(min_updater=3),
                   dict(protocol=1), dict(changes='unknown')):
        with pytest.raises(ValueError):
            classify(info, {**info, **change}, inspect_database(db))

    migrations = list(storage._migration_files())
    for sql in ("UPDATE instruments SET name='converted';", 'CREATE TABLE synthetic(id INTEGER);'):
        n = len(migrations) + 1
        migrations.append((n, f'{n}.sql', hashlib.sha256(sql.encode()).hexdigest(), sql))
    monkeypatch.setattr(storage, '_migration_files', lambda: iter(migrations))
    assert classify(info, release_info(), inspect_database(db)) == 'migration'
    backups = []
    db.initialize(before_migration=backups.append)
    assert len(backups) == 1
    assert storage.Database(backups[0]).applied_migrations() == info['schema']
    assert db.applied_migrations() == info['schema'] + 2
    migrations[0] = (1, 'changed.sql', '0' * 64, '')
    with pytest.raises(storage.StorageError):
        inspect_database(db)


@pytest.fixture
def upgrade(tmp_path):
    root = tmp_path / 'instance'
    for name in ('data', 'config', 'notes'):
        (root / name).mkdir(parents=True)
    (root / 'config' / 'instance-id').write_text('test')
    (root / 'data' / 'stock_analysis.sqlite3').touch()
    (root / 'notes' / 'keep.md').write_text('keep')
    work = tmp_path / 'work'
    work.mkdir()
    docker = Mock(root=root, reference='old', template=tmp_path / 'compose.yaml', env_file=tmp_path / '.env')
    docker.template.touch()
    docker.env_file.touch()
    docker.image.return_value = 'old'
    docker.pull.return_value = ('ref', 'new')
    docker.info.return_value = release_info()
    docker.plan.return_value = dict(applied=release_info()['schema'], pending=[])
    docker.inspect_container.return_value = dict(Image='old', Id='app', State=dict(Running=True))
    docker.control.side_effect = lambda _, __, action, **kw: (
        '{"protocol":2,"status":"idle"}' if action == 'activity' else 'ok')
    return Update(docker, work)


@pytest.mark.parametrize('tamper', ['none', 'backup', 'template', 'env'])
def test_compose_recovery_after_interrupted_switch(upgrade, monkeypatch, tamper):
    from deploy.nas.tools import compose_update as changes

    docker = upgrade.docker
    docker.template.write_bytes(b'original')
    changes.staged(docker).write_bytes(b'candidate')
    change = dict(old=changes.fingerprint(docker), new=changes.digest(b'candidate', docker))
    monkeypatch.setattr(changes, 'preflight', lambda *args: change)
    docker.start.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        upgrade.upgrade()
    assert docker.template.read_bytes() == b'candidate'
    docker.start.side_effect = None
    resumed = Update(docker, upgrade.work)
    if tamper != 'none':
        backup = upgrade.work / (resumed.state['run'] + '.compose.yaml')
        dict(backup=backup, template=docker.template, env=docker.env_file)[tamper].write_bytes(b'unexpected')
        with pytest.raises(RuntimeError, match='保留现场'):
            resumed.recover()
        assert resumed.marker.exists()
        assert docker.stop.call_count == 1
    else:
        resumed.recover()
        assert resumed.state['phase'] == 'rolled-back'
        assert docker.template.read_bytes() == b'original'
        assert not resumed.marker.exists()


@pytest.mark.parametrize('mutation', ['none', 'source', 'writable', 'duplicate', 'seccomp', 'missing'])
def test_synology_compose_220_merge(mutation):
    from copy import deepcopy
    from deploy.nas.tools.compose_update import validate

    flag = 'no-new-privileges:true'
    service = dict(security_opt=[flag, flag, 'seccomp=/test/profile.json'],
                   volumes=[dict(type='bind', source='/nas/config', target='/config', read_only=True),
                            dict(type='bind', source='/nas/notes', target='/notes')])
    current = dict(services=dict(investment=service))
    candidate = deepcopy(current)
    new = candidate['services']['investment']
    new['security_opt'].pop(0)
    new['volumes'].reverse()
    if mutation == 'none':
        validate(current, candidate)
        return
    if mutation == 'source':
        new['volumes'][0]['source'] = '/other'
    elif mutation == 'writable':
        new['volumes'][1]['read_only'] = False
    elif mutation == 'duplicate':
        new['volumes'].append(new['volumes'][0].copy())
    elif mutation == 'seccomp':
        new['security_opt'][1] = 'seccomp=unconfined'
    else:
        new['security_opt'].pop(0)
    with pytest.raises(ValueError):
        validate(current, candidate)


def test_same_version_and_busy_never_stop(upgrade):
    docker = upgrade.docker
    docker.pull.return_value = ('old-ref', 'old')
    assert upgrade.upgrade() == '已是当前版本'
    docker.pull.return_value = ('ref', 'new')
    docker.control.side_effect = ['ok', '{"protocol":2,"status":"busy","reason":"collection"}']
    assert 'collection' in upgrade.upgrade()
    docker.stop.assert_not_called()
    assert not upgrade.latest.exists()


@pytest.mark.parametrize('kind,expected', [('ordinary', 'check'), ('migration', 'release-check'),
                                           ('bootstrap', 'release-check')])
def test_upgrade_validation_policy(upgrade, kind, expected, monkeypatch):
    docker = upgrade.docker
    info = release_info()
    if kind == 'migration':
        older = dict(info, history=info['history'][:-1], schema=info['schema'] - 1)
        docker.info.side_effect = [older, info]
        docker.plan.return_value = dict(applied=older['schema'], pending=info['history'][-1:])
        monkeypatch.setattr(upgrade, 'verify_backup', Mock())
    elif kind == 'bootstrap':
        docker.info.side_effect = [dict(protocol=1, schema=info['schema']), info]
    docker.image.side_effect = ['old', 'new']
    docker.inspect_container.side_effect = lambda root, image: dict(
        Image=image, Id='app', State=dict(Running=True))
    upgrade.upgrade(bootstrap=kind == 'bootstrap')
    assert docker.compose.call_args.args[-1] == expected
    docker.verify.assert_called_once_with('new')


def test_lost_freeze_response_never_removes_unowned_hold(upgrade):
    upgrade.docker.control.side_effect = ['ok', '{"protocol":2,"status":"idle"}', RuntimeError('timeout'), None]
    with pytest.raises(RuntimeError, match='timeout'):
        upgrade.upgrade()
    upgrade.docker.control.side_effect = ['ok']
    with pytest.raises(RuntimeError, match='人工确认'):
        upgrade.recover()
    assert upgrade.state['phase'] == 'freeze-requested'
    upgrade.docker.stop.assert_not_called()


def test_ordinary_failure_switches_back_without_snapshot(upgrade):
    docker = upgrade.docker
    docker.start.side_effect = [RuntimeError('startup failed'), None]
    with pytest.raises(RuntimeError, match='startup failed'):
        upgrade.upgrade()
    assert upgrade.state['phase'] == 'rolled-back'
    assert upgrade.state['backup'] == 'skipped'
    assert (upgrade.root / 'notes' / 'keep.md').read_text() == 'keep'
    assert not list(upgrade.work.rglob('*.sqlite3'))
    with pytest.raises(RuntimeError, match='回退'):
        upgrade.rollback()


def test_migration_backup_failure_prevents_writes(upgrade):
    n = release_info()['schema']
    upgrade.state = dict(run='1' * 32, instance='test', applied=n - 1, target='new')
    upgrade.hold(n)
    db = SimpleNamespace(path=upgrade.root / 'data' / 'stock_analysis.sqlite3',
                         applied_migrations=lambda: n - 1, initialize=Mock(side_effect=OSError('full')))
    with pytest.raises(OSError, match='full'):
        prepare(db, upgrade.marker, 'test')
    proof, = list((db.path.parent / 'backups').glob('*.aborted'))
    assert json.loads(proof.read_bytes()) == json.loads(upgrade.marker.read_bytes())
    with pytest.raises(FileExistsError):
        prepare(db, upgrade.marker, 'test')
    db.initialize.assert_called_once()


def test_scheduled_migration_defers_and_does_not_freeze(upgrade):
    docker = upgrade.docker
    info = release_info()
    older = dict(info, history=info['history'][:-1], schema=info['schema'] - 1)
    docker.info.side_effect = [older, info]
    docker.plan.return_value = dict(applied=older['schema'], pending=info['history'][-1:])
    assert '手动更新' in upgrade.upgrade(scheduled=True)
    docker.stop.assert_not_called()
    assert not upgrade.marker.exists()


def test_image_reference_preserves_other_configuration():
    ref = 'ghcr.io/example/image@sha256:' + 'a' * 64
    previous = 'NAS_ORIGIN=https://example.test\nNAS_SCHEDULES=1\n'
    assert set_reference(previous + 'NAS_IMAGE=old\n', ref) == set_reference(previous, ref)
    with pytest.raises(ValueError):
        set_reference('NAS_IMAGE=old\nNAS_IMAGE=other\n', ref)


def test_upgrade_backup_includes_committed_wal_rows(tmp_path):
    db = storage.Database(tmp_path / 'test.sqlite3')
    db.initialize()
    # One synthetic writer, no concurrent resets or application WAL policy changes.
    conn = sqlite3.connect(db.path)
    try:
        assert conn.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal'
        conn.execute('CREATE TABLE wal_probe (id INTEGER)')
        conn.execute('INSERT INTO wal_probe VALUES (42)')
        conn.commit()
        backup = db.backup(tmp_path / 'upgrade.sqlite3')
    finally:
        conn.close()
    with storage.Database(backup).connection() as reader:
        assert reader.execute('SELECT id FROM wal_probe').fetchone()[0] == 42


def test_migration_post_write_failure_forbids_rollback(upgrade):
    docker = upgrade.docker
    target = release_info()
    old = dict(target, history=target['history'][:-1], schema=target['schema'] - 1)
    docker.info.side_effect = [old, target]
    docker.plan.return_value = dict(applied=old['schema'], pending=target['history'][-1:])
    docker.start.side_effect = RuntimeError('migration interrupted')
    with pytest.raises(RuntimeError, match='migration interrupted'):
        upgrade.upgrade()
    assert upgrade.state['phase'] == 'candidate' and upgrade.marker.exists()
    with pytest.raises(RuntimeError, match='回退'):
        upgrade.rollback()
    docker.start.assert_called_once()


@pytest.mark.parametrize('case', ['created', 'recover', 'ran', 'restarted', 'receipt', 'changed-db'])
def test_migration_candidate_never_started(upgrade, case):
    docker = upgrade.docker
    target = release_info()
    old = dict(target, history=target['history'][:-1], schema=target['schema'] - 1)
    original_plan = dict(applied=old['schema'], pending=[])
    candidate_plan = dict(applied=old['schema'], pending=target['history'][-1:])
    docker.info.side_effect = [old, target]
    docker.plan.side_effect = lambda image, **kw: (candidate_plan if image == 'new' else
                                                   original_plan if case != 'changed-db' else candidate_plan)
    zero = '0001-01-01T00:00:00Z'
    state = dict(Status='created', StartedAt=zero, FinishedAt=zero, Pid=0, Dead=False,
                 Running=False, Paused=False, Restarting=False, OOMKilled=False)
    old_item = docker.inspect_container.return_value

    def start(root, ref):
        if ref == 'ref':
            if case == 'ran':
                state['StartedAt'] = '2026-12-30T09:00:01Z'
            if case == 'receipt':
                backup = upgrade.root / 'data' / 'backups'
                backup.mkdir()
                (backup / f"upgrade-{upgrade.state['run']}.json").touch()
            docker.inspect_container.return_value = dict(Image='new', Id='candidate', State=state,
                                                         RestartCount=int(case == 'restarted'))
            if case == 'recover':
                raise KeyboardInterrupt()
            raise RuntimeError('start failed')
        docker.inspect_container.return_value = old_item

    docker.start.side_effect = start
    if case == 'recover':
        with pytest.raises(KeyboardInterrupt):
            upgrade.upgrade()
        upgrade = Update(docker, upgrade.work)
        upgrade.recover()
    else:
        with pytest.raises(RuntimeError, match='旧库校验失败' if case == 'changed-db' else 'start failed'):
            upgrade.upgrade()
    if case in ('created', 'recover'):
        assert upgrade.state['phase'] == 'rolled-back'
        assert upgrade.state['backup'] == 'candidate-never-started'
        assert not upgrade.marker.exists()
        docker.verify.assert_called_once_with('old')
    else:
        assert upgrade.state['phase'] == 'candidate'
        assert upgrade.marker.exists()
        docker.start.assert_called_once()


@pytest.mark.parametrize('mode,policies,engine,expected', [
    ('compat', [], [], 'probe'),
    ('compat', ['seccomp=unconfined'], ['name=seccomp,profile=default'], 'reject'),
    ('sandbox', ['seccomp=/test/known.json'], ['name=apparmor'], 'host'),
    ('sandbox', ['seccomp=/test/known.json'], ['name=seccomp,profile=default'], 'probe'),
])
def test_xueqiu_preflight_security(upgrade, monkeypatch, mode, policies, engine, expected):
    from deploy.nas.tools import compose_update

    service = dict(environment={'INVESTMENT_XUEQIU': '1', compose_update.CHROMIUM_MODE: mode},
                   security_opt=['no-new-privileges:true', *policies], user='65532:65532',
                   read_only=True, cap_drop=['ALL'])
    monkeypatch.setattr(compose_update, 'render', lambda *args: dict(services=dict(investment=service)))
    check = Mock()
    monkeypatch.setattr(compose_update, 'check_credentials', check)
    docker = upgrade.docker
    docker.docker = ['docker']
    docker.run.return_value = json.dumps(engine)
    if expected == 'probe':
        compose_update.check_runtime(docker, docker.template, 'target', 'image-id')
        check.assert_called_once_with(docker.root / 'secrets/xueqiu')
        command = docker.run.call_args.args[0]
        assert command[1] == 'run' and f'{compose_update.CHROMIUM_MODE}={mode}' in command
        assert '--mount' not in command and '--volume' not in command
        assert command[command.index('--network') + 1] == 'none'
    else:
        with pytest.raises(ValueError, match='宿主未启用' if expected == 'host' else '模式与 seccomp'):
            compose_update.check_runtime(docker, docker.template, 'target', 'image-id')
        check.assert_not_called()


def test_docker_pull_heartbeat_preserves_digest(monkeypatch):
    import subprocess
    from deploy.nas.tools import maintenance_docker

    child = Mock(returncode=0)
    child.communicate.side_effect = [subprocess.TimeoutExpired('docker', 20), (b'Digest: x\n', b'')]
    process = Mock()
    process.__enter__ = Mock(return_value=child)
    process.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(maintenance_docker.subprocess, 'Popen', Mock(return_value=process))
    compose = maintenance_docker.Compose.__new__(maintenance_docker.Compose)
    compose.env = {}
    tick = Mock()
    assert compose.run(['docker', 'pull'], heartbeat=tick) == 'Digest: x'
    tick.assert_called_once()
