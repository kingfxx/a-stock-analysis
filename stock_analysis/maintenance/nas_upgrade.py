"""Candidate-side checks. Data-only conversions also require a numbered migration."""
import hashlib
import json
import os
from pathlib import Path
import re

from stock_analysis.infrastructure.storage import migration_history


def release_info():
    history = migration_history()
    if [v for v, _, _ in history] != list(range(1, len(history) + 1)):
        raise ValueError('迁移序列不连续')
    return dict(protocol=2, schema=history[-1][0], history=history, min_updater=2,
                changes='numbered-migrations', external_files=False, compatible_start=True)


def inspect_database(db):
    applied = db.applied_migrations()
    return dict(applied=applied, pending=migration_history()[applied:])


def prepare(db, marker: Path, instance):
    """Called with exclusive instance and worker locks before starting any service."""
    value = marker.read_text(encoding='ascii')
    if re.fullmatch('[a-f0-9]{32}', value):  # P7 rehearsal, with its own snapshot
        db.initialize()
        return
    request = json.loads(value)
    run = request['run']
    if not re.fullmatch('[a-f0-9]{32}', run) or request['instance'] != instance:
        raise ValueError('维护标记与实例不符')
    if request['schema'] != len(migration_history()) or request['applied'] != db.applied_migrations():
        raise ValueError('预检后迁移状态已改变，请核对升级日志')
    if request['applied'] == request['schema']:
        return

    directory = db.path.parent / 'backups'
    directory.mkdir(exist_ok=True)
    if directory.is_symlink():
        raise ValueError('备份目录不能使用链接')
    # A crash at any step requires reconciliation, never a second migration attempt.
    receipt = directory / f'upgrade-{run}.json'
    with receipt.open('x', encoding='utf-8') as stream:
        registered = False

        def record(backup):
            nonlocal registered
            with backup.open('rb') as source:
                checksum = hashlib.file_digest(source, 'sha256').hexdigest()
                os.fsync(source.fileno())
            json.dump(dict(request, backup=backup.name, sha256=checksum), stream)
            stream.flush()
            os.fsync(stream.fileno())
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            registered = True

        try:
            db.initialize(before_migration=record)
        except Exception:
            # Only this explicit proof permits the host to abort a failed backup.
            if not registered:
                with receipt.with_suffix('.aborted').open('x', encoding='ascii') as failure:
                    json.dump(request, failure)
                    failure.flush()
                    os.fsync(failure.fileno())
            raise
