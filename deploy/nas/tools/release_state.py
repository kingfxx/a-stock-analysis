"""Durable metadata shared by offline and Synology maintenance."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def sync_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_json(path, value, *, mode=None):
    write_bytes(path, (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'),
                mode=mode)


def write_bytes(path, payload, *, mode=None):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.state-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            if mode is not None:
                temporary.chmod(mode)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
