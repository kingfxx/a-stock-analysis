"""Host-only, idempotent provisioning for a registered NAS instance."""
import os
from pathlib import Path
import stat
import sys
from uuid import UUID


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
    for path in (base, base / "profile", base / "author-v1.key"):
        key = path.name == "author-v1.key"
        if not os.path.lexists(path):
            if key:
                continue
            path.mkdir(mode=0o700)
            os.chown(path, 65532, 65532, follow_symlinks=False)
        info = path.lstat()
        mode = stat.S_IFREG | 0o600 if key else stat.S_IFDIR | 0o700
        if (info.st_mode != mode or (info.st_uid, info.st_gid) != (65532, 65532)
                or key and (info.st_nlink != 1 or info.st_size != 32)):
            raise ValueError(f"请人工检查 {path.name} 类型、属主及权限")


if __name__ == "__main__":
    provision(Path(sys.argv[1]))
