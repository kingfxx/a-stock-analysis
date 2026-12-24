"""Host-side, local-only NAS upgrade, rollback and offline recovery."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from getpass import getuser
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from stock_analysis.infrastructure.storage import Database, instance_lock
from . import migration
from .maintenance_docker import Compose
from .migration_files import DATABASE, attributes
from .nas import RELEASE_HOLD, Volumes


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def sync_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_json(path, value):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.state-', delete=False) as stream:
            temporary = Path(stream.name)
            payload = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def volume_layout(root):
    attributes(root)
    for role in ('data', 'notes', 'config', 'secrets'):
        attributes(root / role)
    return Volumes(*(root / role for role in ('data', 'notes', 'config', 'secrets')))


def capture(root, backup):
    volumes = volume_layout(root)
    volumes.check(volumes.data / DATABASE)
    result = migration.export_snapshot(volumes.data, backup, notes_root=volumes.notes,
                                       mode=migration.registered_mode(volumes.config))
    return migration.verify_snapshot(backup, result['manifest_sha256'])


def restore_to_new(bundle, destination, digest, *, accept_legacy_gaps=False, instance_id=None):
    return migration.stage_snapshot(bundle, destination, digest, accept_legacy_gaps=accept_legacy_gaps,
                                    instance_id=instance_id)


class Maintenance:
    def __init__(self, compose, root, work):
        self.compose = compose
        self.root = Path(root).absolute()
        attributes(self.root)
        self.root = self.root.resolve(strict=True)
        requested = Path(work).absolute()
        self.work = requested.parent.resolve(strict=True) / requested.name
        if self.work.is_relative_to(self.root) or self.root.is_relative_to(self.work):
            raise ValueError('发布工作目录须与业务卷分离')
        self.work.mkdir(mode=0o700, exist_ok=True)
        attributes(self.work)
        self.latest = self.work / 'latest.json'

    @contextmanager
    def locked(self):
        with instance_lock(self.work / 'release'), instance_lock(self.root / 'config' / '.release-owner'):
            yield

    def templates(self):
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in self.compose.templates}

    def active(self):
        if not self.latest.exists():
            return None
        run = json.loads(self.latest.read_bytes())['run']
        if len(run) != 32 or any(value not in '0123456789abcdef' for value in run):
            raise ValueError('发布日志标识无效')
        record = json.loads((self.work / run / 'state.json').read_bytes())
        if record['project'] != self.compose.project or record['proxy'] != ('compose.proxy.yaml' in self.templates()):
            raise ValueError('发布日志与选定 Compose 项目不符')
        return record

    def save(self, record, phase, **changes):
        record.update(changes, phase=phase, updated_at=timestamp())
        write_json(self.work / record['run'] / 'state.json', record)

    def hold(self, root, record):
        path = root / 'config' / RELEASE_HOLD
        try:
            with path.open('x', encoding='ascii') as stream:
                stream.write(record['run'])
                stream.flush()
                os.fsync(stream.fileno())
            sync_directory(path.parent)
        except FileExistsError:
            attributes(path)
            if path.read_text(encoding='ascii') != record['run']:
                raise ValueError('已有其他发布维护标记')

    def unhold(self, root, record):
        path = root / 'config' / RELEASE_HOLD
        if os.path.lexists(path):
            attributes(path)
            if path.read_text(encoding='ascii') != record['run']:
                raise ValueError('维护标记不属于本次发布')
            path.unlink()
            sync_directory(path.parent)

    def current(self, target):
        container = self.compose.inspect_container(self.root, target)
        if not container or not container['State']['Running']:
            raise ValueError('当前项目应用未运行')
        self.compose.check_template(self.root, container)
        if self.compose.control(self.root, container['Image'], 'ready') != 'ok':
            raise ValueError('当前应用未就绪')
        return container['Image']

    def validate_templates(self, record):
        if record['templates'] != self.templates():
            raise ValueError('发布后 Compose 模板已改变，需根据原模板核对')

    def new_record(self, old, target, old_info, target_info):
        previous = self.active()
        if previous:
            if previous['phase'] not in ('released', 'rolled-back', 'aborted', 'backed-up'):
                raise ValueError('存在未完成的发布，请先查看状态')
            if self.root != Path(previous.get('active_root', previous['root'])):
                raise ValueError('当前业务目录与上次发布记录不一致')
        volumes = volume_layout(self.root)
        volumes.check(volumes.data / DATABASE)
        if os.path.lexists(volumes.config / RELEASE_HOLD):
            raise ValueError('当前实例已有发布维护标记')
        if Database(volumes.data / DATABASE).check(current=False)['schema_version'] != old_info['schema']:
            raise ValueError('当前镜像和数据库版本不符')
        run = uuid4().hex
        folder = self.work / run
        folder.mkdir(mode=0o700)
        for path in self.compose.templates:
            (folder / path.name).write_bytes(path.read_bytes())
        record = dict(run=run, project=self.compose.project, proxy='compose.proxy.yaml' in self.templates(),
                      root=str(self.root), old=old, target=target, old_schema=old_info['schema'],
                      target_schema=target_info['schema'], instance=volumes.identity(), templates=self.templates(),
                      write_intent=False, started_at=timestamp(), operator=getuser())
        self.save(record, 'preflight')
        write_json(self.latest, {'run': run})
        return record

    def freeze_and_backup(self, record, *, accept_legacy_gaps=False):
        old, root = record['old'], Path(record['root'])
        self.save(record, 'freeze-requested')
        try:
            self.compose.control(root, old, 'freeze')
        except (RuntimeError, ValueError):
            if self.compose.control(root, old, 'ready', optional=True) == 'ok':
                self.save(record, 'aborted')
            elif self.compose.control(root, old, 'prepared', optional=True) == 'ok':
                self.save(record, 'frozen')
            raise
        self.save(record, 'frozen')
        self.hold(root, record)
        self.compose.stop(root, old)
        self.save(record, 'stopped')
        backup = self.work / record['run'] / 'snapshot'
        snapshot = capture(root, backup)
        record.update(backup=str(backup), backup_sha256=snapshot['manifest_sha256'],
                      backup_captured_at=snapshot['manifest']['captured_at'],
                      accept_legacy_gaps=accept_legacy_gaps)
        self.save(record, 'snapshot-ready')
        migration._check_legacy(snapshot['manifest'], accept_legacy_gaps)

    def boot_held(self, root, image, record):
        self.validate_templates(record)
        self.hold(root, record)
        self.compose.start(root, image)
        self.compose.wait(root, image, 'prepared')
        self.compose.compose(root, image, 'exec', '-T', 'investment', 'python', '/app/nas.py', 'release-check')

    def open_writes(self, root, image, record, phase):
        self.save(record, 'admitting', active_root=str(root), active_image=image, write_intent=True,
                  final_phase=phase)
        self.unhold(root, record)
        if self.compose.control(root, image, 'ready', optional=True) != 'ok':
            self.compose.control(root, image, 'resume')
        self.compose.wait(root, image, 'ready')
        self.save(record, phase)

    def finish(self, record):
        self.validate_templates(record)
        if record['phase'] != 'admitting' or not record['write_intent']:
            raise ValueError('当前没有待完成的放行')
        root, image = Path(record['active_root']), record['active_image']
        if root != self.root:
            raise ValueError('应使用状态记录中的活动目录重试放行')
        container = self.compose.inspect_container(root, image)
        if not container or container['Image'] != image:
            raise ValueError('待放行镜像或业务卷与记录不符')
        if os.path.lexists(root / 'config' / RELEASE_HOLD):
            self.boot_held(root, image, record)
        else:
            self.compose.start(root, image)
        self.open_writes(root, image, record, record['final_phase'])
        return record

    def upgrade(self, target_ref, *, accept_legacy_gaps=False):
        target = self.compose.image(target_ref)
        old = self.current(target)
        if old == target:
            raise ValueError('当前已经运行目标镜像')
        old_info, target_info = self.compose.info(old), self.compose.info(target)
        if target_info['schema'] < old_info['schema']:
            raise ValueError('升级目标的数据库版本较旧')
        record = self.new_record(old, target, old_info, target_info)
        try:
            self.freeze_and_backup(record, accept_legacy_gaps=accept_legacy_gaps)
            self.save(record, 'candidate')
            self.boot_held(self.root, target, record)
            self.open_writes(self.root, target, record, 'released')
        except (OSError, RuntimeError, ValueError) as exc:
            if not record['write_intent'] and record['phase'] not in ('aborted', 'preflight'):
                try:
                    self.rollback(record)
                except (OSError, RuntimeError, ValueError) as rollback_error:
                    raise RuntimeError(f'升级中止，回退未完成，保留现场。{rollback_error}') from exc
                raise RuntimeError(f'升级未通过，已回退。{exc}') from exc
            raise
        return record

    def backup(self, *, accept_legacy_gaps=False):
        old = self.current('sha256:' + '0' * 64)
        info = self.compose.info(old)
        record = self.new_record(old, old, info, info)
        try:
            self.freeze_and_backup(record, accept_legacy_gaps=accept_legacy_gaps)
        except (OSError, RuntimeError, ValueError):
            if record['phase'] not in ('aborted', 'preflight'):
                self.rollback(record)
            raise
        self.boot_held(self.root, old, record)
        self.open_writes(self.root, old, record, 'backed-up')
        return record

    def unchanged(self, root, record):
        if record['target_schema'] != record['old_schema']:
            return False
        original = migration.verify_snapshot(record['backup'], record['backup_sha256'])
        try:
            with TemporaryDirectory(dir=self.work, prefix='compare-') as temporary:
                recent = capture(root, Path(temporary) / 'snapshot')
        except (OSError, RuntimeError, ValueError):
            return False
        return recent['manifest']['files'] == original['manifest']['files']

    def rollback(self, record):
        if record['write_intent']:
            raise ValueError('写入可能已开放，拒绝自动回退或恢复旧快照。保留当前数据')
        self.validate_templates(record)
        root, old, target = Path(record['root']), record['old'], record['target']
        phases = ('freeze-requested', 'frozen', 'stopped', 'snapshot-ready', 'candidate', 'recovering')
        if self.root != root or record['phase'] not in phases:
            raise ValueError('发布状态或目标目录不支持自动回退')
        active = Path(record.get('recovery_root', root))
        container_root = Path(record.get('container_root', root))
        if active != container_root:
            try:
                container = self.compose.inspect_container(active, old)
                container_root = active
            except ValueError:
                container = self.compose.inspect_container(container_root, old)
        else:
            container = self.compose.inspect_container(container_root, old)
        if record['phase'] == 'freeze-requested':
            if not container or container['Image'] != old or not container['State']['Running']:
                raise ValueError('冻结结果不明确，保留当前现场')
            if self.compose.control(root, old, 'ready', optional=True) == 'ok':
                self.save(record, 'aborted')
                return record
            if self.compose.control(root, old, 'prepared', optional=True) != 'ok':
                raise ValueError('当前应用尚未完成冻结')
            self.hold(root, record)
            self.save(record, 'frozen')
        if container:
            if container['Image'] not in (old, target):
                raise ValueError('无法确认故障实例的镜像')
            self.compose.stop(container_root, container['Image'])
        if record.get('recovery_root'):
            active = Path(record['recovery_root'])
        elif record['phase'] == 'candidate' and not self.unchanged(root, record):
            active = root.parent / f'{root.name}-restored-{record["run"]}'
            restore_to_new(record['backup'], active, record['backup_sha256'],
                           accept_legacy_gaps=record['accept_legacy_gaps'], instance_id=record['instance'])
            self.save(record, 'recovering', recovery_root=str(active))
        if active != root:
            markers = volume_layout(active).markers(record['instance'])
            if not all(path.is_file() for path, _ in markers):
                self.compose.register_restore(active, old)
            volume_layout(active).check(active / 'data' / DATABASE)
        self.boot_held(active, old, record)
        self.open_writes(active, old, record, 'rolled-back')
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('upgrade', 'backup', 'rollback', 'finish', 'status'):
        command = commands.add_parser(action)
        command.add_argument('--project', required=True)
        command.add_argument('--root', type=Path, required=True)
        command.add_argument('--work', type=Path, required=True)
        command.add_argument('--proxy', action='store_true')
        if action in ('upgrade', 'backup'):
            command.add_argument('--accept-legacy-gaps', action='store_true')
        if action == 'upgrade':
            command.add_argument('--image', required=True)
    restore = commands.add_parser('restore')
    restore.add_argument('--bundle', type=Path, required=True)
    restore.add_argument('--output', type=Path, required=True)
    restore.add_argument('--manifest-sha256', required=True)
    restore.add_argument('--accept-legacy-gaps', action='store_true')
    args = parser.parse_args()
    try:
        if args.action == 'restore':
            result = restore_to_new(args.bundle, args.output, args.manifest_sha256,
                                    accept_legacy_gaps=args.accept_legacy_gaps)
        else:
            operator = Maintenance(Compose(args.project, proxy=args.proxy), args.root, args.work)
            with operator.locked():
                if args.action in ('status', 'rollback', 'finish'):
                    result = operator.active()
                    if args.action != 'status':
                        if result is None:
                            raise ValueError('无可继续处理的发布日志')
                        result = operator.rollback(result) if args.action == 'rollback' else operator.finish(result)
                elif args.action == 'backup':
                    result = operator.backup(accept_legacy_gaps=args.accept_legacy_gaps)
                else:
                    result = operator.upgrade(args.image, accept_legacy_gaps=args.accept_legacy_gaps)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
