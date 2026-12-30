"""Manual DSM update. No app dependencies or access to source archives."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from time import monotonic
from uuid import uuid4

from . import compose_update as changes
from .compose_update import fingerprint
from .release_state import sync_directory, write_bytes, write_json
from .synology_docker import Synology


def classify(old, target, plan):
    history = target.get('history')
    if (target.get('protocol') != 2 or target.get('min_updater') != 2
            or target.get('external_files') is not False or target.get('compatible_start') is not True
            or target.get('changes') != 'numbered-migrations'
            or not history or len(history) != target['schema']):
        raise ValueError('候选版本未声明兼容性，必须人工核对')
    for n, (version, name, digest) in enumerate(history, 1):
        if version != n or not name.endswith('.sql') or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('候选迁移清单无效')
    applied = plan['applied']
    if (applied != old['schema'] or not 0 < applied <= len(history)
            or plan['pending'] != history[applied:]
            or old['protocol'] == 2 and old.get('history') != history[:applied]):
        raise ValueError('实际迁移历史与镜像不匹配')
    return 'migration' if applied < len(history) else 'ordinary'


class Update:
    def __init__(self, docker, work, *, started=None):
        self.docker = docker
        self.root = docker.root
        self.work = work
        self.marker = self.root / 'config' / '.nas-release-hold'
        self.instance = (self.root / 'config' / 'instance-id').read_text(encoding='ascii').strip()
        self.latest = work / 'latest.json'
        self.state = json.loads(self.latest.read_bytes()) if self.latest.exists() else {}
        self.started = self.last = monotonic() if started is None else started
        self.timings = []
        docker.progress = self.progress

    def progress(self, label):
        now = monotonic()
        seconds = now - self.last
        self.last = now
        self.timings.append(dict(stage=label, seconds=round(seconds, 3)))
        print(f'[{now - self.started:6.1f}s] {label}  +{seconds:.1f}s', flush=True)

    def save(self, phase, **changes):
        self.progress(phase)
        self.state.update(timings=self.timings, elapsed_seconds=round(self.last - self.started, 3))
        self.state.update(changes, phase=phase)
        write_json(self.latest, self.state)
        write_json(self.work / (self.state['run'] + '.json'), self.state)

    def hold(self, schema):
        request = dict(run=self.state['run'], instance=self.instance, applied=self.state['applied'],
                       schema=schema, target=self.state['target'])
        with self.marker.open('x', encoding='ascii') as stream:
            json.dump(request, stream)
            stream.flush()
            # DSM often runs the task as root. The container UID must read this
            # non-secret request on the read-only /config mount.
            self.marker.chmod(0o644)
            os.fsync(stream.fileno())
        sync_directory(self.marker.parent)

    def check_owner(self):
        if (self.marker.is_symlink() or json.loads(self.marker.read_bytes())['run'] != self.state['run']
                or self.instance != self.state['instance']):
            raise RuntimeError('维护标记或实例不匹配，不自动解除')

    def current(self, expected):
        item = self.docker.inspect_container(self.root, expected)
        if not item or item['Image'] != expected or not item['State']['Running']:
            raise RuntimeError('运行实例已变更')
        self.docker.check_template(self.root, item)
        return item

    def start(self, ref, image, *, light=False):
        self.check_owner()
        if self.state['kind'] == 'restart':
            self.docker.start_original(image, self.state['container'])
        else:
            self.docker.start(self.root, ref)
        self.progress('容器启动命令完成')
        self.docker.wait(self.root, image, 'prepared')
        self.current(image)
        self.progress('维护模式就绪')
        self.docker.compose(self.root, ref, 'exec', '-T', 'investment', 'python', '/app/nas.py',
                            'check' if light else 'release-check', timeout=900)
        self.progress('挂载和迁移历史校验' if light else '放行前完整校验')

    def admit(self, image, ref, final):
        self.check_owner()
        if fingerprint(self.docker) != self.state['config']:
            raise RuntimeError('升级过程中部署配置已改变')
        if final == 'released' and (self.state.get('compose_change') or {}).get('activate'):
            self.docker.compose(self.root, ref, 'exec', '-T', 'investment', 'python', '-c',
                                'from stock_analysis.domains.xueqiu.profile_guard import check_mount; check_mount()')
        self.save('admitting', active=image, reference=ref, final=final, write_intent=True)
        self.finish()

    def finish(self):
        state, docker = self.state, self.docker
        if state.get('phase') != 'admitting' or not state.get('write_intent') or state['instance'] != self.instance:
            raise ValueError('没有可续办的放行事务')
        image = state['active']
        self.current(image)
        if docker.image(state['reference'], require_pin=False) != image:
            raise ValueError('镜像引用已变化')
        if docker.reference != state['reference']:
            if fingerprint(docker) != state['config']:
                raise RuntimeError('配置已变更')
            docker.persist(state['reference'])
        if os.path.lexists(self.marker):
            self.check_owner()
            docker.wait(self.root, image, 'prepared')
            self.marker.unlink()
            sync_directory(self.marker.parent)
        if docker.control(self.root, image, 'prepared', optional=True) == 'ok':
            docker.control(self.root, image, 'resume')
        self.progress('解除维护并请求恢复')
        docker.verify(image)
        change = state.get('compose_change')
        if change and state['final'] == 'released':
            path = changes.staged(docker)
            if path.is_file() and not path.is_symlink() and path.read_bytes() == docker.template.read_bytes():
                path.unlink()
                sync_directory(path.parent)
        self.save(state['final'])

    def rollback(self):
        """Only a held release with a verified compatible database can be rolled back."""
        state, docker = self.state, self.docker
        if (state.get('write_intent') or state.get('legacy') or state['kind'] != 'ordinary'
                or state['phase'] not in ('stopped', 'candidate', 'recovering')
                or not state.get('compose_change') and state['config'] != fingerprint(docker)):
            raise RuntimeError('不允许自动回退，保留现场')
        self.check_owner()
        old = state['old']
        change = state.get('compose_change')
        if change:
            changes.original(docker, self.work, state)
        ref = state['old_ref'] if change else 'investment-local:nas-previous'
        if docker.image(ref, require_pin=False) != old:
            raise RuntimeError('回退镜像已变更')
        item = docker.inspect_container(self.root, old)
        if item and item['Image'] not in (old, state['target']):
            raise RuntimeError('存在未知容器')
        self.save('recovering')
        if item:
            docker.stop(self.root, item['Image'])
        if docker.plan(old, stopped=True) != dict(applied=state['applied'], pending=[]):
            raise RuntimeError('旧镜像无法读取当前数据库')
        if change:
            write_bytes(docker.template, changes.original(docker, self.work, state))
            self.save('recovering', config=change['old'])
        self.start(ref, old)
        self.admit(old, ref, 'rolled-back')

    def restart_held(self, *, light=False):
        state = self.state
        if state['config'] != fingerprint(self.docker) or state['write_intent']:
            raise RuntimeError('配置或放行状态变化，拒绝重启')
        self.start(state['old_ref'], state['old'], light=light)
        self.admit(state['old'], state['old_ref'], 'released')
        return '原容器安全重启完成'

    def upgrade(self, *, scheduled=False, bootstrap=False, check=False, restart=False):
        docker, root = self.docker, self.root
        if (self.state.get('phase') not in (None, 'released', 'rolled-back', 'aborted')
                or os.path.lexists(self.marker)):
            raise RuntimeError('存在未完成事务，请先查看 status')
        old = docker.image(docker.reference, require_pin=False)
        item = self.current(old)
        if docker.control(root, old, 'ready') != 'ok':
            raise RuntimeError('应用尚未就绪')
        self.progress('当前实例检查')
        pending = not restart and os.path.lexists(changes.staged(docker))
        if pending and scheduled:
            return '待升级 Compose 需手动预检和更新'
        ref, image = (docker.reference, old) if restart else docker.pull()
        if not restart:
            self.progress('拉取并核对镜像')
        change = changes.preflight(docker, ref) if pending else None
        config = fingerprint(docker)
        if isinstance(docker, Synology) and not restart:
            changes.check_runtime(docker, changes.staged(docker) if change else docker.template, ref, image)
        if change:
            changes.staged_payload(docker, change)
        if not restart and old == image and not change:
            docker.verify(old)
            return '已是当前版本'
        old_info = docker.info(old)
        target = old_info if restart else docker.info(image)
        legacy = old_info['protocol'] == 1
        if legacy and not (bootstrap or check):
            raise ValueError('协议 1 需要人工核对后运行 bootstrap')
        plan = docker.plan(image)
        kind = classify(old_info, target, plan)
        if restart:
            if kind != 'ordinary' or legacy:
                raise RuntimeError('安全重启需要协议 2 且无待执行迁移')
            kind = 'restart'
        print(f'{old} -> {ref} ({kind})', flush=True)
        if legacy and kind != 'ordinary':
            raise ValueError('首次接入需要同结构的过渡版本')
        if legacy and check:
            return '协议 1，需人工确认无业务活动后使用 bootstrap'
        if not legacy:
            activity = json.loads(docker.control(root, old, 'activity'))
            if activity.get('protocol') != 2 or activity.get('status') != 'idle':
                return ('暂缓重启 ' if restart else '暂缓升级 ') + str(activity.get('reason', 'unknown'))
        if check or (scheduled and kind != 'ordinary'):
            return '仅预检，未冻结。迁移需手动更新' if kind == 'migration' else '预检通过'
        database = root / 'data' / 'stock_analysis.sqlite3'
        required = database.stat().st_size * 2 if kind == 'migration' else 0
        if shutil.disk_usage(database.parent).free < required + 64 * 1024**2:
            raise RuntimeError('数据卷可用空间不足')
        if isinstance(docker, Synology):
            docker.check_stop(item)
        if not restart:
            docker.retain(old)
        if self.current(old)['Id'] != item['Id']:
            raise RuntimeError('预检期间容器已变化')
        if fingerprint(docker) != config or (change and change['old'] != config):
            raise RuntimeError('预检期间部署配置已改变')
        self.state = dict(run=uuid4().hex, old=old, old_ref=docker.reference, target=image, target_ref=ref,
                          instance=self.instance, container=item['Id'], config=config, legacy=legacy,
                          applied=plan['applied'], schema=target['schema'], kind=kind,
                          backup='pending' if kind == 'migration' else 'skipped', write_intent=False)
        if change:
            changes.staged_payload(docker, change)
            self.state['compose_change'] = change
            changes.backup(docker, self.work, self.state)
        self.save('freeze-requested')
        try:
            if docker.control(root, old, 'freeze') != 'ok':
                raise RuntimeError('冻结未确认')
        except Exception:
            if docker.control(root, old, 'ready', optional=True) == 'ok':
                self.save('aborted')
            raise
        self.save('frozen')
        self.hold(target['schema'])
        if self.current(old)['Id'] != item['Id'] or docker.control(root, old, 'prepared') != 'ok':
            raise RuntimeError('冻结状态变化')
        docker.stop(root, old)
        self.save('stopped')
        if restart:
            return self.restart_held(light=True)
        if docker.plan(image, stopped=True) != plan or fingerprint(docker) != self.state['config']:
            raise RuntimeError('停机复核不一致，保留现场')
        self.save('candidate', config=change['new'] if change else self.state['config'])
        try:
            if change:
                changes.switch(docker, change)
            self.start(ref, image, light=kind == 'ordinary' and not legacy)
            if kind == 'migration':
                self.verify_backup()
            self.admit(image, ref, 'released')
        except Exception:
            if self.state.get('write_intent'):
                raise
            if kind == 'migration':
                self.check_failed_backup()
                if self.state['kind'] == 'migration':
                    self.check_unstarted_candidate()
            if self.state['kind'] == 'ordinary' and not legacy:
                self.rollback()
            raise
        return '升级完成'

    def check_failed_backup(self):
        """Accept only an explicit failure before the first migration write."""
        record = self.state
        aborted = self.root / 'data' / 'backups' / ('upgrade-' + record['run'] + '.aborted')
        self.check_owner()
        if (aborted.is_file() and not aborted.is_symlink() and not aborted.parent.is_symlink()
                and json.loads(aborted.read_bytes()) == json.loads(self.marker.read_bytes())):
            self.docker.stop(self.root, record['target'])
            if self.docker.plan(record['old'], stopped=True) != dict(applied=record['applied'], pending=[]):
                raise RuntimeError('旧库校验失败')
            request = json.loads(self.marker.read_bytes())
            write_json(self.marker, dict(request, schema=record['applied'], target=record['old']), mode=0o644)
            self.save('recovering', kind='ordinary', backup='failed-before-migration')

    def check_unstarted_candidate(self):
        """Retarget the hold only after proving a migration candidate never executed."""
        record, docker = self.state, self.docker
        if (record['phase'] != 'candidate' or record['backup'] != 'pending' or record['legacy']
                or record['write_intent'] or fingerprint(docker) != record['config']):
            return
        self.check_owner()
        if record.get('compose_change'):
            changes.original(docker, self.work, record)
        item = docker.inspect_container(self.root, record['target'])
        if (not item or not item.get('Id') or item['Id'] == record['container']
                or item['Image'] != record['target'] or item.get('RestartCount') != 0):
            return
        state = item['State']
        zero = '0001-01-01T00:00:00Z'
        if (state.get('Status') != 'created' or state.get('Pid') != 0
                or state.get('StartedAt') != zero or state.get('FinishedAt') != zero
                or any(state.get(flag) is not False for flag in ('Running', 'Paused', 'Restarting', 'OOMKilled', 'Dead'))):
            return
        docker.check_template(self.root, item)
        backup = self.root / 'data' / 'backups' / ('upgrade-' + record['run'])
        if (backup.parent.is_symlink() or any(os.path.lexists(backup.with_suffix(ext))
                                             for ext in ('.json', '.aborted'))):
            return
        request = dict(run=record['run'], instance=self.instance, applied=record['applied'],
                       schema=record['schema'], target=record['target'])
        restored = dict(request, schema=record['applied'], target=record['old'])
        if json.loads(self.marker.read_bytes()) not in (request, restored):
            raise RuntimeError('维护标记与迁移候选不匹配，保留现场')
        if docker.plan(record['old'], stopped=True) != dict(applied=record['applied'], pending=[]):
            raise RuntimeError('旧库校验失败，保留现场')
        write_json(self.marker, restored, mode=0o644)
        self.save('recovering', kind='ordinary', backup='candidate-never-started')

    def verify_backup(self):
        directory = self.root / 'data' / 'backups'
        receipt = directory / ('upgrade-' + self.state['run'] + '.json')
        data = json.loads(receipt.read_bytes())
        if (any(data[key] != self.state[key] for key in ('instance', 'run', 'applied', 'schema', 'target'))
                or not re.fullmatch(r'pre-migration-[0-9TZ]+\.sqlite3', data['backup'])):
            raise RuntimeError('升级备份登记不符')
        path = directory / data['backup']
        if path.is_symlink() or receipt.is_symlink() or directory.is_symlink():
            raise RuntimeError('升级备份路径不可信')
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        if digest.hexdigest() != data['sha256']:
            raise RuntimeError('升级备份摘要不一致')
        self.save('candidate', backup=data['backup'], sha256=data['sha256'])

    def recover(self):
        state, docker = self.state, self.docker
        if state.get('phase') == 'admitting':
            return self.finish()
        if state.get('phase') == 'stopped' and state['kind'] == 'restart':
            return self.restart_held()
        if state.get('phase') in ('frozen', 'stopped') and not state.get('write_intent'):
            item = docker.inspect_container(self.root, state['old'])
            if item and item['Id'] == state['container'] and not item['State']['Running']:
                if state['kind'] == 'restart':
                    return self.restart_held()
                if state['phase'] == 'frozen' and not state.get('legacy'):
                    self.check_owner()
                    docker.check_exit(item)
                    request = json.loads(self.marker.read_bytes())
                    write_json(self.marker, dict(request, schema=state['applied'], target=state['old']))
                    self.marker.chmod(0o644)
                    self.save('stopped', kind='restart', backup='skipped')
                    return self.restart_held()
        if state.get('phase') == 'candidate' and state['kind'] == 'migration':
            self.check_failed_backup()
            if state['kind'] == 'migration':
                self.check_unstarted_candidate()
            if state['kind'] == 'migration':
                self.check_owner()
                self.current(state['target'])
                if docker.control(self.root, state['target'], 'prepared') != 'ok':
                    raise RuntimeError('迁移未完成，需要人工核对')
                self.verify_backup()
                docker.compose(self.root, state['target'], 'exec', '-T', 'investment', 'python',
                               '/app/nas.py', 'release-check', timeout=900)
                return self.admit(state['target'], state['target_ref'], 'released')
        if state.get('phase') in ('freeze-requested', 'frozen'):
            item = self.current(state['old'])
            if item['Id'] != state['container'] or self.instance != state['instance']:
                raise RuntimeError('不能确认冻结归属')
            if os.path.lexists(self.marker):
                self.check_owner()
                self.marker.unlink()
                sync_directory(self.marker.parent)
            if docker.control(self.root, state['old'], 'prepared', optional=True) == 'ok':
                if state['phase'] != 'frozen':
                    raise RuntimeError('冻结响应未知，需人工确认')
                docker.control(self.root, state['old'], 'resume')
            docker.verify(state['old'])
            self.save('aborted')
            return
        self.rollback()


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    parser.add_argument('action', nargs='?', default='update',
                        choices=['update', 'restart', 'bootstrap', 'check', 'scheduled', 'status', 'finish', 'recover'])
    action = parser.parse_args().action
    folder = Path.cwd()
    work = folder / '.nas-update'
    work.mkdir(mode=0o700, exist_ok=True)
    if work.is_symlink():
        raise RuntimeError('升级目录不允许软链接')
    if action == 'status':
        path = work / 'latest.json'
        print(path.read_text(encoding='utf8') if path.exists() else '没有升级记录')
        return
    with (work / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        started = monotonic()
        update = Update(Synology(folder), work, started=started)
        try:
            if action == 'finish':
                update.finish()
            elif action == 'recover':
                update.recover()
            else:
                print(update.upgrade(restart=action == 'restart', check=action == 'check', scheduled=action == 'scheduled',
                                     bootstrap=action == 'bootstrap'))
        finally:
            print(f'本次总耗时 {monotonic() - update.started:.1f} 秒', flush=True)
