"""NAS profile admission and author-key continuity. No browser or HTTP dependencies."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile

ROOT = Path("/var/lib/investment-xueqiu")
PARENT = Path("/run/secrets")


def nas():
    return os.getenv("INVESTMENT_MODE") == "nas"


def enabled():
    return nas() and os.getenv("INVESTMENT_XUEQIU") == "1"


def check_mount():
    if not enabled():
        raise ValueError("NAS 未启用雪球专用挂载")
    mounts = {p[4]: p[5].split(",") for p in map(str.split, Path("/proc/self/mountinfo").read_text().splitlines())}
    if ("rw" not in mounts.get(str(ROOT), ()) or "ro" not in mounts.get(str(PARENT), ())
            or (PARENT/"xueqiu").is_symlink() or not ROOT.samefile(PARENT/"xueqiu")):
        raise ValueError("雪球挂载缺失或读写模式错误")
    for path in (ROOT, ROOT/"profile"):
        if path == ROOT/"profile" and not os.path.lexists(path):
            continue
        info = path.lstat()
        if (info.st_uid, info.st_gid, info.st_mode) != (65532, 65532, stat.S_IFDIR | 0o700):
            raise ValueError("雪球目录需要 65532:65532 和 0700")
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise ValueError("雪球目录不可读写")


@contextmanager
def exclusive():
    if not nas():
        yield None
        return
    import fcntl
    check_mount()
    fd = os.open(ROOT/"browser.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("雪球浏览器正在使用中") from None
        yield fd
    finally:
        os.close(fd)


def validate_version(conn, version):
    versions = {r[0] for r in conn.execute("SELECT version FROM xueqiu_author_keys")}
    if versions and (not version or versions != {version}):
        raise ValueError("匿名化密钥缺失或与历史版本不匹配，请恢复原密钥")
    if not versions and conn.execute("SELECT 1 FROM xueqiu_posts LIMIT 1").fetchone():
        raise ValueError("历史帖子缺少密钥版本，已阻止写入")


def key_status(conn, folder):
    path = folder/"author-v1.key"
    if not os.path.lexists(path):
        validate_version(conn, None)
        return None
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 32
            or nas() and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (65532, 65532, 0o600)):
        raise ValueError("匿名化密钥文件、属主或权限异常")
    secret = path.read_bytes()
    validate_version(conn, sha256(secret).hexdigest()[:16])
    return secret


def state():
    file = ROOT/"account.json"
    if file.is_symlink():
        raise ValueError("雪球状态文件异常")
    if not file.exists():
        return {}
    data = json.loads(file.read_text())
    if (not isinstance(data, dict) or data.get("status") not in ("pending","expired","unknown","valid","logout")
            or not isinstance(data.get("manual_required",False),bool)):
        raise ValueError("雪球状态文件异常")
    return data


def record(status, verified=False):
    if not enabled():
        return
    data = state()
    if status in ("expired","logout"):
        data["manual_required"] = True
    elif status == "valid":
        data["manual_required"] = False
    data.update(status=status, boot=boot_id())
    if verified:
        data["checked"] = datetime.now(timezone.utc).isoformat()
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as out:
        out.write(json.dumps(data).encode())
    os.replace(out.name, ROOT/"account.json")


def boot_id():
    return Path("/proc/1/stat").read_text().rsplit(")", 1)[1].split()[19]


def cooldown(conn):
    row = conn.execute("SELECT cooldown_until FROM collection_provider_state WHERE source_system='xueqiu'").fetchone()
    return row and row[0] and datetime.fromisoformat(row[0]) > datetime.now(timezone.utc)


def admit(conn):
    if not nas():
        return
    with exclusive():
        if state().get("manual_required"):
            raise ValueError("请人工重新登录雪球")
        if cooldown(conn):
            raise ValueError("雪球来源冷却中")
        key_status(conn, ROOT)
