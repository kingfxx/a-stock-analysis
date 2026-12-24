"""Offline, one-time NAS snapshot export, verification and volume staging."""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
from uuid import uuid4

from stock_analysis.domains.research.reports.report_backup import report_files
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.storage import Database, instance_lock
from stock_analysis.maintenance.runtime_activity import background_reason

if __package__:
    from .migration_evidence import data_path, embedded_references, verify_evidence
    from .migration_files import (DATABASE, MANIFEST, DATA_DIRS, MINIMAL_DATA_DIRS, attributes, checked_file,
                                  collision_check, file_kind, file_record, minimal_file, portable, signature, tree_files)
else:
    from migration_evidence import data_path, embedded_references, verify_evidence
    from migration_files import (DATABASE, MANIFEST, DATA_DIRS, MINIMAL_DATA_DIRS, attributes, checked_file,
                                 collision_check, file_kind, file_record, minimal_file, portable, signature, tree_files)


_FORMAT = 'investment-nas-snapshot-v1'
_MINIMAL_FORMAT = 'investment-nas-snapshot-minimal-v1'
_FORMATS = {'full': _FORMAT, 'minimal': _MINIMAL_FORMAT}
_HASH = re.compile(r'[a-f0-9]{64}')
_NOTES_CONFIG = '{"directory":"/notes"}\n'


def _json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


@contextmanager
def _new_directory(target):
    target.mkdir(mode=0o700)
    owned = attributes(target)
    try:
        yield
    except BaseException:
        current = attributes(target)
        if (current.st_dev, current.st_ino) == (owned.st_dev, owned.st_ino):
            shutil.rmtree(target)
        raise


def _disjoint(destination, *sources):
    if any(destination.is_relative_to(path) or path.is_relative_to(destination) for path in sources):
        raise ValueError('源目录和迁移输出目录必须独立')


def _notes_root(data):
    config = data / 'notes-settings.json'
    if config.exists() or config.is_symlink():
        config, _ = checked_file(data, config.name)
        location = Path(json.loads(config.read_text(encoding='utf-8'))['directory'])
        if not location.is_absolute() or not stat.S_ISDIR(attributes(location).st_mode):
            raise ValueError('笔记设置需要已存在的本机绝对路径')
        return location.resolve(strict=True)
    return data / 'investment_notes'


def _legacy_verification_files(connection):
    def portable_evidence(value):
        try:
            name = data_path(value)
        except ValueError:
            return None
        return name if name.startswith('data/verification/') and file_kind(name) else None

    for table, column in (('legacy_imports', 'path'), ('legacy_valuation_snapshots', 'source_path'),
                          ('report_overrides', 'source_path'), ('market_price_sources', 'file_path'),
                          ('market_financial_sources', 'file_path')):
        for (value,) in connection.execute(f'SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL'):
            if name := portable_evidence(value):
                yield name
    for _, value in embedded_references(connection):
        if name := portable_evidence(value):
            yield name


def _inventory(source, notes, evidence, history, docs, *, directories=DATA_DIRS.keys()):
    selected = {}

    def include(root, relative, name, *, required=True):
        kind = file_kind(name)
        if not kind:
            raise ValueError(f'文件不在迁移范围内：{name}')
        try:
            path, info = checked_file(root, relative)
        except FileNotFoundError:
            if required:
                raise
            return
        selected[name] = path, signature(info)

    for rel, path in docs.items():
        include(source, path.relative_to(source).as_posix(), 'data/' + rel)
    for directory in directories - {'company_reports'}:
        root = source / directory
        if root.exists() or root.is_symlink():
            for relative, path, info in tree_files(root, skip=('.',)):
                name = f'data/{directory}/{relative}'
                if file_kind(name):
                    selected[name] = path, signature(info)
    if notes.exists() or notes.is_symlink():
        for relative, path, info in tree_files(notes, skip=('.',)):
            name = 'notes/' + relative
            if file_kind(name):
                selected[name] = path, signature(info)
    for name, required in evidence.items():
        if not name.startswith('data/verification/'):
            raise ValueError('额外证据必须位于 verification/samples、reports 或 audits')
        include(source, name.removeprefix('data/'), name, required=required)
    for relative in history:
        include(source, 'backups/' + relative, 'history/' + relative)
    collision_check([*selected, 'data/' + DATABASE])
    return selected


def _disk_space(parent, required):
    if shutil.disk_usage(parent).free < required:
        raise ValueError('迁移暂存位置可用空间不足')


def export_snapshot(source, destination, *, verification=(), history=(), notes_root=None, mode='full'):
    """Hold the source instance lock while capturing a closed application's data."""
    if mode not in _FORMATS:
        raise ValueError('迁移模式无效')
    minimal = mode == 'minimal'
    if minimal and (verification or history):
        raise ValueError('精简模式不接受额外验收文件或历史备份')
    directories = MINIMAL_DATA_DIRS if minimal else DATA_DIRS.keys()
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if not stat.S_ISDIR(attributes(source).st_mode):
        raise ValueError('源数据目录不存在')
    source = source.resolve(strict=True)
    destination = destination.parent.resolve(strict=True) / destination.name
    def current_notes():
        if notes_root is None:
            return _notes_root(source)
        path = Path(notes_root).absolute()
        if not stat.S_ISDIR(attributes(path).st_mode):
            raise ValueError('NAS 笔记卷无效')
        return path.resolve(strict=True)

    notes = current_notes()
    _disjoint(destination, source, notes)
    db = Database(checked_file(source, DATABASE)[0])
    with ExitStack() as stack:
        stack.enter_context(instance_lock(db.path))
        for lock in ('stock-workers', 'automatic-backup'):
            stack.enter_context(process_lock(db.path, lock, timeout=0))
        if (source / 'collection_sources').is_dir():
            attributes(source / 'collection_sources')
            stack.enter_context(instance_lock(source / 'collection_sources' / 'archive-operation'))
        if background_reason(db):
            raise ValueError('源数据仍有采集、同步或分析占用')
        wal = db.path.with_name(db.path.name + '-wal')

        def database_signature():
            return signature(attributes(db.path)), signature(attributes(wal)) if wal.exists() else None

        before = database_signature()
        captured_at = datetime.now(timezone.utc).isoformat()
        _disk_space(destination.parent, db.path.stat().st_size)
        with _new_directory(destination):
            snapshot = Database(db.backup(destination / 'data' / DATABASE))
            discovered = {}
            if not minimal:
                with snapshot.connection() as conn:
                    discovered = dict.fromkeys(_legacy_verification_files(conn), False)
            discovered.update(dict.fromkeys(('data/' + value for value in verification), True))
            docs = report_files(db, snapshot)
            inventory = _inventory(source, notes, discovered, history, docs, directories=directories)
            _disk_space(destination.parent, sum(stamp[2] for _, stamp in inventory.values()))
            files = {'data/' + DATABASE: file_record(snapshot.path, 'database')}
            for name, (path, stamp) in sorted(inventory.items()):
                files[name] = file_record(path, file_kind(name), destination / name, expected=stamp)
            if _inventory(source, current_notes(), discovered, history, report_files(db, snapshot),
                          directories=directories) != inventory:
                raise ValueError('源文件清单在快照期间改变')
            if database_signature() != before:
                raise ValueError('导出期间源数据库发生变化')
            summary, legacy = verify_evidence(snapshot, files, minimal=minimal)
            manifest = {'format': _FORMATS[mode], 'captured_at': captured_at,
                        'files': files, 'database': summary, 'legacy': legacy}
            return _write_manifest(destination / MANIFEST, manifest)


def _write_manifest(path, manifest):
    payload = _json(manifest)
    with path.open('xb') as stream:
        stream.write(payload)
    return {'manifest_sha256': hashlib.sha256(payload).hexdigest(), 'manifest': manifest}


def _load_manifest(path, expected=None):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError('迁移清单 SHA-256 不符')
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or set(manifest) != {'format', 'captured_at', 'files', 'database', 'legacy'}
            or manifest['format'] not in _FORMATS.values() or not isinstance(manifest['files'], dict)
            or 'data/' + DATABASE not in manifest['files']):
        raise ValueError('迁移清单结构无效')
    collision_check(manifest['files'])
    for name, record in manifest['files'].items():
        if (not isinstance(record, dict) or set(record) != {'kind', 'size', 'sha256'} or not file_kind(name)
                or file_kind(name) != record['kind'] or type(record['size']) is not int
                or (manifest['format'] == _MINIMAL_FORMAT and not minimal_file(name))
                or record['size'] < 0 or not isinstance(record['sha256'], str) or not _HASH.fullmatch(record['sha256'])):
            raise ValueError(f'迁移文件声明无效：{name}')
    return manifest, digest


def _verify_files(manifest, files):
    if set(files) != set(manifest):
        raise ValueError('迁移目录的文件缺失或含清单外文件')
    for name, entry in manifest.items():
        if file_record(files[name], entry['kind']) != entry:
            raise ValueError(f'迁移文件大小或哈希不符：{name}')


def _verify_database(path, manifest):
    summary, legacy = verify_evidence(Database(path), manifest['files'], minimal=manifest['format'] == _MINIMAL_FORMAT)
    if summary != manifest['database'] or legacy != manifest['legacy']:
        raise ValueError('数据库与快照验收清单不符')


def verify_snapshot(bundle, expected=None):
    bundle = Path(bundle).absolute()
    files = {name: path for name, path, _ in tree_files(bundle)}
    if MANIFEST not in files:
        raise ValueError('迁移清单缺失或导出尚未完成')
    manifest, digest = _load_manifest(files.pop(MANIFEST), expected)
    _verify_files(manifest['files'], files)
    _verify_database(bundle / 'data' / DATABASE, manifest)
    return {'manifest_sha256': digest, 'manifest': manifest}


def _check_legacy(manifest, accepted):
    if not accepted and any(item['matched_by'] == 'unresolved' for item in manifest['legacy']):
        raise ValueError('存在历史来源缺件，需核对清单后显式确认')


def registered_mode(config):
    """Use the recorded profile when backing up a previously imported instance."""
    manifest = config / MANIFEST
    if not (manifest.exists() or manifest.is_symlink()):
        return 'full'
    pin = checked_file(config, 'migration.sha256')[0].read_text(encoding='ascii')
    registered, _ = _load_manifest(checked_file(config, MANIFEST)[0], pin)
    return 'minimal' if registered['format'] == _MINIMAL_FORMAT else 'full'


def stage_snapshot(bundle, destination, expected, *, accept_legacy_gaps=False, instance_id=None):
    if not _HASH.fullmatch(expected or ''):
        raise ValueError('导入需要另行核对的清单 SHA-256')
    bundle, destination = Path(bundle).absolute(), Path(destination).absolute()
    destination = destination.parent.resolve(strict=True) / destination.name
    _disjoint(destination, bundle.resolve(strict=True))
    if destination.exists() or destination.is_symlink():
        raise ValueError('迁移暂存目录必须不存在')
    result = verify_snapshot(bundle, expected)
    manifest = result['manifest']
    _check_legacy(manifest, accept_legacy_gaps)
    _disk_space(destination.parent, sum(item['size'] for item in manifest['files'].values()))
    with _new_directory(destination):
        for name, entry in sorted(manifest['files'].items()):
            source, info = checked_file(bundle, name)
            if file_record(source, entry['kind'], destination / name, expected=signature(info)) != entry:
                raise ValueError(f'暂存时迁移文件改变：{name}')
        identity = instance_id or str(uuid4())
        for role in ('data', 'notes', 'config', 'secrets'):
            (destination / role).mkdir(exist_ok=True)
            if role != 'config':
                (destination / role / '.nas-target').write_text(f'{role}:{identity}', encoding='ascii')
        (destination / 'data' / 'notes-settings.json').write_bytes(_NOTES_CONFIG.encode())
        config = destination / 'config'
        manifest_bytes = (bundle / MANIFEST).read_bytes()
        if hashlib.sha256(manifest_bytes).hexdigest() != expected:
            raise ValueError('暂存时迁移清单改变')
        (config / MANIFEST).write_bytes(manifest_bytes)
        (config / 'migration.sha256').write_text(expected, encoding='ascii')
        if accept_legacy_gaps:
            (config / 'accepted-legacy.sha256').write_text(expected, encoding='ascii')
        (config / 'instance-id').write_text(identity, encoding='ascii')
    return {'manifest_sha256': expected, 'instance_id': identity}


def check_staged(data, notes, config):
    """Validate the copied volumes immediately before NAS registers the instance."""
    pin = checked_file(config, 'migration.sha256')[0].read_text(encoding='ascii')
    if not _HASH.fullmatch(pin):
        raise ValueError('暂存迁移摘要无效')
    manifest, _ = _load_manifest(checked_file(config, MANIFEST)[0], pin)
    approval = config / 'accepted-legacy.sha256'
    accepted = ((approval.exists() or approval.is_symlink()) and
                checked_file(config, approval.name)[0].read_text(encoding='ascii') == pin)
    _check_legacy(manifest, accepted)
    files = {}
    for role, folder in (('data', data), ('notes', notes)):
        for name, path, _ in tree_files(folder):
            if name == '.nas-target' or (role == 'data' and name in (DATABASE + '.lock', 'notes-settings.json')):
                continue
            files[f'{role}/{name}'] = path
    if checked_file(data, 'notes-settings.json')[0].read_bytes() != _NOTES_CONFIG.encode():
        raise ValueError('NAS 笔记目录设置不符')
    expected = {name: item for name, item in manifest['files'].items() if not name.startswith('history/')}
    _verify_files(expected, files)
    _verify_database(data / DATABASE, manifest)


def main():
    parser = argparse.ArgumentParser(description='NAS 一次性离线迁移')
    commands = parser.add_subparsers(dest='action', required=True)
    export = commands.add_parser('export')
    export.add_argument('--data', type=Path, required=True)
    export.add_argument('--output', type=Path, required=True)
    export.add_argument('--mode', choices=_FORMATS, default='full')
    export.add_argument('--verification-file', action='append', default=[])
    export.add_argument('--history-backup', action='append', default=[])
    verify = commands.add_parser('verify')
    verify.add_argument('--bundle', type=Path, required=True)
    verify.add_argument('--manifest-sha256')
    stage = commands.add_parser('stage')
    stage.add_argument('--bundle', type=Path, required=True)
    stage.add_argument('--output', type=Path, required=True)
    stage.add_argument('--manifest-sha256', required=True)
    stage.add_argument('--accept-legacy-gaps', action='store_true')
    args = parser.parse_args()
    if args.action == 'export':
        result = export_snapshot(args.data, args.output, verification=args.verification_file,
                                 history=args.history_backup, mode=args.mode)
    elif args.action == 'verify':
        result = verify_snapshot(args.bundle, args.manifest_sha256)
    else:
        result = stage_snapshot(args.bundle, args.output, args.manifest_sha256, accept_legacy_gaps=args.accept_legacy_gaps)
    manifest = result.pop('manifest', None)
    if manifest is not None:
        result.update(files=len(manifest['files']), schema=manifest['database']['schema'],
                      unresolved=sum(item['matched_by'] == 'unresolved' for item in manifest['legacy']))
        if manifest['format'] == _MINIMAL_FORMAT:
            result.update(mode='minimal', excluded=sum(item['matched_by'] == 'excluded' for item in manifest['legacy']))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
