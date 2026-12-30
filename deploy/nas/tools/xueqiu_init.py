"""Host-only, idempotent provisioning for a registered NAS instance."""
import os
from pathlib import Path
import stat
import sys
from uuid import UUID


def check_path(path):
    key = path.name == 'author-v1.key'
    info = path.lstat()
    mode = stat.S_IFREG | 0o600 if key else stat.S_IFDIR | 0o700
    if (info.st_mode != mode or (info.st_uid, info.st_gid) != (65532, 65532)
            or key and (info.st_nlink != 1 or info.st_size != 32)):
        raise ValueError(f'请人工检查 {path.name} 类型、属主及权限')


def check_credentials(base):
    if base.parent.is_symlink():
        raise ValueError('secrets 不允许软链接')
    check_path(base)
    check_path(base / 'profile')
    key = base / 'author-v1.key'
    if os.path.lexists(key):
        check_path(key)


def provision(root):
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("请指定无链接的绝对实例路径")
    for role in ("config", "secrets", "notes", "data"):
        folder = root / role
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("实例目录无效")
    identity = root / "config" / "instance-id"
    if identity.is_symlink() or not identity.is_file():
        raise ValueError("实例标识无效")
    value = identity.read_text().strip()
    if str(UUID(value)) != value or UUID(value).version != 4:
        raise ValueError("实例标识无效")
    for role in ("data", "notes", "secrets"):
        marker = root / role / ".nas-target"
        if marker.is_symlink() or not marker.is_file() or marker.read_text().strip() != f"{role}:{value}":
            raise ValueError("挂载标识不匹配")
    base = root / "secrets" / "xueqiu"
    for path in (base, base / 'profile'):
        if not os.path.lexists(path):
            path.mkdir(mode=0o700)
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchown(fd, 65532, 65532)
                # DSM inherited ACLs can leave mkdir(mode=0700) with a different mode.
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)
        check_path(path)
    check_credentials(base)


if __name__ == "__main__":
    provision(Path(sys.argv[1]))
