"""Consume clean shutdown evidence under the database instance lock."""
import json
import os
from pathlib import Path

from stock_analysis.infrastructure.storage import migration_history


def file_identity(info):
    if not info.st_ino:
        raise ValueError('无法验证数据库文件身份')
    return [info.st_dev, info.st_ino]


def _evidence(db, info):
    for suffix in ('-wal', '-shm', '-journal'):
        if Path(str(db.path) + suffix).exists():
            raise ValueError('数据库仍有日志文件')
    return dict(policy=1, path=str(db.path), file=file_identity(info),
                size=info.st_size, modified=info.st_mtime_ns, changed=info.st_ctime_ns,
                schema=db.applied_migrations())


def _marker(db):
    return db.path.with_name(db.path.name + '.clean-shutdown.json')


def consume_clean_shutdown(db):
    try:
        stream = _marker(db).open('r+b')
    except FileNotFoundError:
        return '无正常退出凭据'
    with stream:
        previous = stream.read(4097)
        # A successful flush invalidates the marker before any SQLite writes.
        # If it fails, do not start with a replayable marker.
        stream.seek(0)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())
    try:
        evidence = json.loads(previous)
        current = _evidence(db, db.path.stat())
    except (ValueError, OSError):
        return '退出凭据无效或文件身份无法确认'
    if current != evidence:
        return '数据库状态已变更'
    if current['schema'] != len(migration_history()):
        return '存在待执行迁移'
    return ''


def record_clean_shutdown(db, opened):
    try:
        info = db.path.stat()
        if file_identity(opened) != file_identity(info):
            return
        evidence = _evidence(db, info)
        marker = _marker(db)
        temporary = marker.with_suffix('.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump(evidence, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, marker)
        finally:
            temporary.unlink(missing_ok=True)
    except (ValueError, OSError) as exc:
        print(f'未登记正常退出凭据：{exc}', flush=True)
