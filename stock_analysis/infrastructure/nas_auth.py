"""Local NAS administrator credentials and revocable, in-memory sessions."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
from threading import Lock
from time import monotonic


_LOG = logging.getLogger(__name__)
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
IDLE = 30 * 60
LIFETIME = 12 * 60 * 60
RETRY = 60


def _derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1,
                          maxmem=192 * 1024**2, dklen=32)


def _credential_directory(folder):
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_mode & 0o077:
        raise RuntimeError('NAS 认证卷必须为独立的私有目录')


def _credential(folder, identity):
    _credential_directory(folder)
    path = folder / 'administrator.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077 or path.stat().st_size > 1024:
        raise RuntimeError('NAS 管理员未配置或认证文件权限无效')
    record = json.loads(path.read_text(encoding='ascii'))
    if (not isinstance(record, dict) or set(record) != {'version', 'instance', 'salt', 'digest'}
            or record['version'] != 1 or record['instance'] != identity
            or not re.fullmatch(r'[a-f0-9]{32}', record['salt'])
            or not re.fullmatch(r'[a-f0-9]{64}', record['digest'])):
        raise RuntimeError('NAS 管理员凭据无效或实例不匹配')
    return bytes.fromhex(record['salt']), bytes.fromhex(record['digest'])


def provision(folder, identity, password, *, reset=False):
    """Caller owns the application instance lock and uses a local terminal."""
    _credential_directory(folder)
    path = folder / 'administrator.json'
    if reset:
        _credential(folder, identity)
    elif path.exists() or path.is_symlink():
        raise RuntimeError('NAS 管理员已初始化')
    if len(password) < 15 or len(password.encode()) > 512:
        raise ValueError('密码至少 15 字符，且 UTF-8 长度不超过 512 字节')
    salt = secrets.token_bytes(16)
    record = {'version': 1, 'instance': identity, 'salt': salt.hex(),
              'digest': _derive(password, salt).hex()}
    fd, temporary = tempfile.mkstemp(prefix='.administrator-', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as output:
            json.dump(record, output)
            output.flush()
            os.fsync(output.fileno())
        if reset:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
        directory = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    _LOG.warning('NAS 管理员凭据%s', '已离线重置' if reset else '已初始化')


@dataclass
class Session:
    created: float
    last_seen: float


class NasAuth:
    def __init__(self, folder, identity, *, clock=monotonic):
        self.salt, self.digest = _credential(folder, identity)
        self.clock = clock
        self.lock = Lock()
        self.password_slot = Lock()
        self.sessions = {}
        self.failures = 0
        self.retry_at = 0
        self.last_failure = None

    @staticmethod
    def _key(token):
        if token and _TOKEN.fullmatch(token):
            return hashlib.sha256(token.encode('ascii')).digest()
        return None

    def _expire(self, now):
        for key, session in tuple(self.sessions.items()):
            if now - session.created >= LIFETIME or now - session.last_seen >= IDLE:
                del self.sessions[key]

    def login(self, password, current=None):
        # Bound expensive password verification to one operation at a time.
        if not self.password_slot.acquire(blocking=False):
            return None, RETRY
        try:
            now = self.clock()
            if now < self.retry_at:
                return None, max(1, int(self.retry_at - now + .999))
            if self.last_failure is not None and now - self.last_failure >= 5 * RETRY:
                self.failures = 0
            if len(password.encode()) > 512 or not hmac.compare_digest(_derive(password, self.salt), self.digest):
                self.failures += 1
                self.last_failure = self.clock()
                if self.failures >= 5:
                    self.retry_at = self.last_failure + RETRY
                    _LOG.warning('NAS 登录暂时限速')
                    return None, RETRY
                _LOG.warning('NAS 登录被拒绝')
                return None, 0
            self.failures = 0
            self.last_failure = None
            token = secrets.token_urlsafe(32)
            with self.lock:
                now = self.clock()
                self._expire(now)
                self.sessions.pop(self._key(current), None)
                if len(self.sessions) >= 32:
                    oldest = min(self.sessions, key=lambda key: self.sessions[key].last_seen)
                    del self.sessions[oldest]
                self.sessions[self._key(token)] = Session(now, now)
            _LOG.warning('NAS 管理员登录成功')
            return token, 0
        finally:
            self.password_slot.release()

    def valid(self, token):
        with self.lock:
            now = self.clock()
            self._expire(now)
            session = self.sessions.get(self._key(token))
            if session is None:
                return False
            session.last_seen = now
            return True

    def revoke(self, token):
        with self.lock:
            if self.sessions.pop(self._key(token), None):
                _LOG.warning('NAS 会话已注销')

    def revoke_all(self):
        # Serialize with a login in progress so it cannot publish after revocation.
        with self.password_slot, self.lock:
            self.sessions.clear()
        _LOG.warning('NAS 会话已全部撤销')
