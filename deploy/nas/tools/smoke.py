"""Exercise the local image with disposable, networkless Compose instances."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from time import monotonic, sleep
from tempfile import TemporaryDirectory
from uuid import uuid4


COMPOSE = Path(__file__).resolve().parents[1] / "test" / "compose.yaml"

PROBE = """
from pathlib import Path
import os, requests, time
from stock_analysis.infrastructure.storage import Database

assert os.getuid() != 0
assert not any(Path(p).exists() for p in ('.git', 'tests', '.env', 'stock_analysis/desktop'))
assert Path('web/pages/index.html').is_file()
assert Path('stock_analysis/domains/industries/resources/sws_intermediate.pem').is_file()
session = requests.Session()
session.trust_env = False
base = 'http://127.0.0.1:8765'
for attempt in range(60):
    try:
        response = session.get(base, timeout=2)
        break
    except requests.ConnectionError:
        time.sleep(1)
else:
    raise RuntimeError('listener unavailable')
assert response.status_code == 503
for method, url in [('GET', '/api/maintenance/restore/status'), ('PUT', '/api/notes/document'),
                    ('POST', '/api/stocks/initialize')]:
    assert session.request(method, base + url, timeout=3).status_code == 503
db = Database()
assert db.check()['instruments'] == 1
with db.connection() as conn:
    assert conn.execute('SELECT name FROM instruments').fetchone()[0] == '隔离测试'
    assert conn.execute("SELECT enabled FROM collection_schedules WHERE schedule_id='offline'").fetchone()[0]
    assert not conn.execute("SELECT 1 FROM collection_operations WHERE status='running'").fetchone()
    for table in ('collection_schedule_slots', 'legacy_imports', 'ai_analysis_runs'):
        assert not conn.execute('SELECT 1 FROM ' + table).fetchone()
assert Path('/notes/test.txt').read_text() == '隔离测试'
"""

INTERRUPT = """
from stock_analysis.infrastructure.storage import Database, utc_now
with Database().connection(write=True) as conn:
    conn.execute("INSERT INTO collection_operations(operation_id, task_key, status, started_at) "
                 "VALUES ('daily:p2','daily_snapshot','running',?)", (utc_now(),))
    for state in ('running', 'complete'):
        conn.execute("INSERT INTO collection_batches(operation_id, domain, dataset, source_system, trigger_type, status) "
                     "VALUES ('daily:p2','offline','sample','offline','manual',?)", (state,))
    conn.execute("INSERT INTO collection_provider_state(source_system, cooldown_until, denials, updated_at) "
                 "VALUES ('offline','2099-01-01T00:00:00+00:00',2,?)", (utc_now(),))
"""

RECOVERED = """
from stock_analysis.infrastructure.storage import Database
with Database().connection() as conn:
    assert conn.execute("SELECT status FROM collection_operations WHERE operation_id='daily:p2'").fetchone()[0]=='failed'
    assert sorted(r[0] for r in conn.execute("SELECT status FROM collection_batches WHERE operation_id='daily:p2'")) == ['complete','failed']
    assert tuple(conn.execute("SELECT cooldown_until,denials FROM collection_provider_state WHERE source_system='offline'").fetchone()) == ('2099-01-01T00:00:00+00:00',2)
"""

WORKER = """
from pathlib import Path
import time
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.storage import Database, utc_now
db = Database()
with process_lock(db.path, 'stock-workers', shared=True):
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(operation_id,task_key,status,started_at) "
                     "VALUES ('daily:cancel','daily_snapshot','running',?)", (utc_now(),))
    Path('/notes/started').touch()
    for _ in range(300):
        with db.connection() as conn:
            if conn.execute("SELECT cancel_requested FROM collection_operations WHERE operation_id='daily:cancel'").fetchone()[0]:
                break
        time.sleep(.1)
    else:
        raise RuntimeError('cancellation not requested')
    with db.connection(write=True) as conn:
        conn.execute("UPDATE collection_operations SET status='cancelled' WHERE operation_id='daily:cancel'")
    time.sleep(.4)
    Path('/notes/drained').touch()
"""

DISK_FULL = """
from pathlib import Path
import sqlite3
from nas import main
import sys
root = Path('/app/data')
(root / '.nas-target').write_text('data:' + Path('/config/instance-id').read_text())
sys.argv = ['nas.py', 'create']
try:
    main()
except sqlite3.OperationalError as exc:
    assert exc.sqlite_errorcode == sqlite3.SQLITE_FULL, exc
else:
    raise AssertionError('tiny volume did not fill')
assert not (root / '.nas-volume').exists()
assert not Path('/notes/.nas-volume').exists()
"""


def check_full_volume(root, image, env):
    command = ['docker', 'run', '--pull', 'never', '--rm', '--read-only', '--network', 'none',
               '--cap-drop', 'ALL', '--user', env['NAS_UID'] + ':' + env['NAS_GID'],
               '--tmpfs', '/tmp:rw,mode=1777,size=16m', '--tmpfs', '/app/data:rw,mode=1777,size=128k']
    for role, target in [('notes', '/notes'), ('config', '/config'), ('secrets', '/run/secrets')]:
        access = '' if role == 'notes' else ',readonly'
        command.extend(['--mount', f'type=bind,source={root / role},target={target}{access}'])
    subprocess.run([*command, '--entrypoint', 'python', image, '-c', DISK_FULL], check=True, timeout=60)
    print('SQLite full on disposable 128 KiB tmpfs: no volume registered', flush=True)

SEED = """
from pathlib import Path
from stock_analysis.infrastructure.storage import Database
db = Database()
db.ensure_instrument('600000', '隔离测试')
with db.connection(write=True) as conn:
    conn.execute('''INSERT INTO collection_schedules
        (schedule_id,task_key,enabled,timezone,local_time,updated_at)
        VALUES ('offline','indices',1,'Asia/Shanghai','00:00','2026-01-01T00:00:00+08:00')''')
Path('/notes/test.txt').write_text('隔离测试')
cache = Path('/app/data/fundamentals')
cache.mkdir()
(cache / '000001.json').write_text('{"code":"000001","reports":[]}')
"""


def verify_startup(logs, *, conservative):
    """Check the latest startup, separating main-database and backup checks."""
    stages = []
    for line in logs.splitlines():
        _, marker, timing = line.partition('[NAS启动] ')
        if not marker:
            continue
        _, _, stage = timing.partition('  ')
        if stage.startswith(('保守启动（', '正常启动（')):
            stages.clear()
        stages.append(stage)

    expected = '保守启动（' if conservative else '正常启动（'
    if not stages or not stages[0].startswith(expected):
        raise RuntimeError(f'NAS 启动路径不符，预期 {expected[:-1]}：{stages[:1]}')
    for label in ('数据库检查收尾', '个股采集恢复', '初始化结束'):
        if label not in stages:
            raise RuntimeError(f'缺少 NAS 启动耗时日志：{label}')

    main_database = stages[:stages.index('数据库检查收尾')]
    if main_database.count('初始化 foreign_key_check') != 1 or '完整性校验 foreign_key_check' in main_database:
        raise RuntimeError('NAS 启动主库应仅执行一次外键检查')
    if main_database.count('SQLite integrity_check') != int(conservative):
        raise RuntimeError(f'NAS 主库完整性检查次数与启动路径不符：{stages[0]}')
    if any(label in stages for label in ('融资字段校验', '财务 JSON 校验', '指数行情存储校验')):
        raise RuntimeError('NAS 启动执行了仅供手动运行的专项校验')


def exercise(root, image):
    project = 'nas-smoke-' + uuid4().hex[:12]
    uid = os.getuid() if hasattr(os, 'getuid') else 65532
    gid = os.getgid() if hasattr(os, 'getgid') else 65532
    if not uid or not gid:
        raise RuntimeError("Run as an unprivileged user")
    env = dict(os.environ, NAS_IMAGE=image, NAS_ROOT=str(root), NAS_UID=str(uid), NAS_GID=str(gid),
               COMPOSE_DISABLE_ENV_FILE='1', COMPOSE_ANSI='never')
    command = ['docker', 'compose', '-p', project, '-f', str(COMPOSE)]
    print(project, flush=True)

    def compose(*args, reject=None):
        result = subprocess.run([*command, *args], env=env, capture_output=True, timeout=120)
        output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
        if reject:
            if not result.returncode or reject not in output:
                raise RuntimeError(f'Expected refusal: {reject}\n{output}')
        elif result.returncode:
            raise RuntimeError(output)
        return result.stdout.decode('utf-8')

    def run(*args, reject=None):
        return compose('run', '--pull', 'never', '--rm', '-T', *args, reject=reject)

    def control(action, reject=None):
        return compose('exec', '-T', 'investment', 'python', '/app/nas.py', action, reject=reject)

    def wait_ready():
        start = monotonic()
        while monotonic() - start < 60:
            try:
                if control('ready').strip() == 'ok':
                    print(f'Ready after {monotonic()-start:.2f}s from first poll', flush=True)
                    return
            except RuntimeError:
                pass
            sleep(.3)
        raise RuntimeError('Readiness timeout')

    def wait_health(container, expected):
        deadline = monotonic() + 65
        while monotonic() < deadline:
            status = subprocess.check_output(['docker', 'inspect', '--format',
                                              '{{.State.Health.Status}}', container]).strip()
            if status == expected.encode():
                return
            sleep(1)
        raise RuntimeError(f'Docker health did not reach {expected}')

    identity = str(uuid4())
    for name in ('config', 'data', 'notes'):
        (root / name).mkdir()
        if name != 'config':
            (root / name / '.nas-target').write_text(f'{name}:{identity}')
    config = root / 'config' / 'instance-id'
    config.write_text(identity)
    path = root / 'data' / 'stock_analysis.sqlite3'
    try:
        # Some Desktop engines synthesize missing host paths even with create_host_path=false.
        run('investment', 'create', reject='secrets')
        if path.exists():
            raise RuntimeError('Provisioned without a secrets mount')
        (root / 'secrets').mkdir(exist_ok=True)
        (root / 'secrets' / '.nas-target').write_text(f'secrets:{identity}')
        check_full_volume(root, image, env)
        run('investment', 'serve', reject='挂载缺失')
        if path.exists():
            raise RuntimeError('Unexpected database creation')
        run('investment', 'create')
        run('investment', 'create', reject='禁止重复初始化')
        config.write_text(str(uuid4()))
        run('investment', 'serve', reject='实例标识不匹配')
        config.write_text(identity)
        saved = path.with_suffix('.saved')
        path.rename(saved)
        run('investment', 'serve', reject='数据库缺失')
        if path.exists():
            raise RuntimeError('Missing database recreated')
        saved.rename(path)
        run('investment', 'check')
        run('--entrypoint', 'python', 'investment', '-c', SEED)
        print('Provisioning, wrong identity, missing database and repeat refusal passed', flush=True)
        for cycle in (1, 2):
            compose('up', '--pull', 'never', '-d', '--force-recreate')
            container = compose('ps', '-q', 'investment').strip()
            info = json.loads(subprocess.check_output(['docker', 'inspect', container]))[0]
            host = info['HostConfig']
            if host['NetworkMode'] != 'none' or host['PortBindings'] or not host['ReadonlyRootfs']:
                raise RuntimeError('Container isolation mismatch')
            if host['RestartPolicy']['Name'] != 'unless-stopped':
                raise RuntimeError('Unexpected restart policy')
            wait_ready()
            verify_startup(compose('logs', 'investment'), conservative=cycle == 1)
            control('live')
            assert json.loads(control('activity'))['status'] == 'idle'
            compose('exec', '-T', 'investment', 'python', '-c', PROBE)
            if cycle == 1:
                run('investment', 'serve', reject='Another application')
                wait_health(container, 'healthy')
                config.write_text(str(uuid4()))
                control('ready', reject='unavailable')
                control('live')
                wait_health(container, 'unhealthy')
                if '连续三次未就绪' not in compose('logs', 'investment'):
                    raise RuntimeError('No health warning logged')
                config.write_text(identity)
                control('ready')
                wait_health(container, 'healthy')
                if subprocess.check_output(['docker', 'inspect', '--format', '{{.RestartCount}}', container]).strip() != b'0':
                    raise RuntimeError('Health failure restarted the container')
                print('Docker healthy -> unhealthy -> healthy, no restart', flush=True)
                compose('exec', '-T', 'investment', 'python', '-c', INTERRUPT)
                control('freeze', reject='collection')
                control('ready')
                # Kill only the identified disposable container with synthetic interrupted work.
                subprocess.run(['docker', 'kill', '--signal=KILL', container], check=True, timeout=20)
                compose('up', '--pull', 'never', '-d')
                wait_ready()
                verify_startup(compose('logs', 'investment'), conservative=True)
                compose('exec', '-T', 'investment', 'python', '-c', RECOVERED)
                control('freeze')
                control('live')
                control('ready', reject='unavailable')
                control('resume')
                control('ready')
                print('Busy refusal, crash recovery, cooldown and resume passed', flush=True)
                compose('exec', '-d', '-T', 'investment', 'python', '-c', WORKER)
                for _ in range(100):
                    if (root / 'notes' / 'started').exists():
                        break
                    sleep(.1)
                else:
                    raise RuntimeError('Synthetic worker did not start')
                control('freeze', reject='worker')
            else:
                compose('exec', '-T', 'investment', 'python', '-c', RECOVERED)
                control('freeze')
                control('freeze', reject='already-frozen')
            start = monotonic()
            compose('stop', 'investment')
            code = subprocess.check_output(['docker', 'wait', container], timeout=20).strip()
            if code != b'0':
                raise RuntimeError(f'Unexpected exit: {code}')
            if cycle == 1 and not (root / 'notes' / 'drained').exists():
                raise RuntimeError('Container exited before worker cleanup')
            print(f'Cycle {cycle}: isolated HTTP, data, schedule, notes, SIGTERM exit 0 in {monotonic()-start:.2f}s', flush=True)
        # Import the synthetic database into a fresh pair of authorized directories.
        run('--entrypoint', 'python', 'investment', '-c',
            "from stock_analysis.infrastructure.storage import Database; Database().backup('/app/data/sample.sqlite3')")
        for role in ('data', 'notes'):
            (root / role).rename(root / ('old-' + role))
            (root / role).mkdir()
            (root / role / '.nas-target').write_text(f'{role}:{identity}')
        shutil.copyfile(root / 'old-data' / 'sample.sqlite3', path)
        run('investment', 'import-sample')
        run('investment', 'import-sample', reject='禁止重复初始化')
        run('--entrypoint', 'python', 'investment', '-c',
            "from stock_analysis.infrastructure.storage import Database; assert Database().check()['instruments']==1")
        print('Synthetic import and duplicate refusal passed', flush=True)
    except Exception:
        print(compose('logs', '--tail', '20'))
        raise
    finally:
        compose('down', '--timeout', '10')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', default='investment-local:isolated')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='investment-smoke-') as directory:
        exercise(Path(directory), args.image)
