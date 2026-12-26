"""Owner-only OAuth session storage on the NAS app's private volume."""
import json
import math
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from uuid import uuid4

from stock_analysis.domains.research.ai.ai_provider import PLAN_SCOPE


NAS_AI_ROOT = Path('/var/lib/investment-ai')
MAX_CREDENTIAL_BYTES = 128 * 1024


class NasCredentials:
    def __init__(self, directory=NAS_AI_ROOT):
        self.directory = Path(directory)
        self.path = self.directory / 'credentials.json'

    def check(self):
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('NAS AI 凭据目录必须由应用用户独占，权限为 0700')

    def load(self):
        self.check()
        try:
            with os.fdopen(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                    raise ValueError('NAS AI 凭据文件权限无效')
                data = stream.read(MAX_CREDENTIAL_BYTES + 1)
        except FileNotFoundError:
            return None
        if len(data) > MAX_CREDENTIAL_BYTES:
            raise ValueError('NAS AI 凭据大小无效')
        return json.loads(data)

    def _write(self, path, data):
        self.check()
        with NamedTemporaryFile(dir=self.directory, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                temporary.replace(path)
                fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                temporary.unlink(missing_ok=True)

    def save(self, record):
        self._write(self.path, json.dumps(record, allow_nan=False).encode())

    def clear(self):
        self.check()
        self.path.unlink(missing_ok=True)

    def import_session(self, data):
        fields = ('client_id', 'subject', 'account_ref', 'access_token', 'refresh_token', 'id_token')
        record = json.loads(data)
        if (not isinstance(record, dict) or set(record) - {*fields, 'name', 'email', 'scopes', 'expires_at'}
                or any(not isinstance(record.get(key), str) or not record[key] for key in fields)
                or not record['client_id'].startswith('oaiapp_')
                or not isinstance(record.get('scopes'), list)
                or not all(isinstance(scope, str) for scope in record['scopes'])
                or PLAN_SCOPE not in record['scopes']
                or type(record.get('expires_at')) not in (float, int) or not math.isfinite(record['expires_at'])
                or any(record.get(key) is not None and not isinstance(record[key], str) for key in ('name', 'email'))):
            raise ValueError('导入需要完整的 ChatGPT 套餐授权')
        host_id = self.directory / 'host-id'
        if not host_id.exists():
            self._write(host_id, f'urn:uuid:{uuid4()}\n'.encode())
        self.save(record)
