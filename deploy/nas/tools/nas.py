"""Image entrypoint. Provisioning is explicit and never part of restart."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import shutil
import sys
from uuid import UUID

if __name__ == "__main__":
    from control_socket import ACTIONS, query
    if len(sys.argv) == 2 and sys.argv[1] in ACTIONS:
        raise SystemExit(query(sys.argv[1]))
    if sys.argv[1:] == ["serve"]:
        # Capture a stop even during the first imports, before a listener exists.
        stop_pending = False

        def early_stop(*_):
            global stop_pending
            stop_pending = True

        signal.signal(signal.SIGTERM, early_stop)
        signal.signal(signal.SIGINT, early_stop)

from stock_analysis.infrastructure.runtime_settings import runtime_settings
from stock_analysis.infrastructure.storage import Database, DEFAULT_DATABASE, instance_lock


def check_container():
    if not runtime_settings().isolated or os.geteuid() == 0:
        raise RuntimeError("需要非 root NAS 隔离环境")
    check_isolation({p.name for p in Path("/sys/class/net").iterdir()},
                    Path("/proc/self/mountinfo").read_text())


def check_isolation(interfaces, mountinfo):
    if interfaces != {"lo"}:
        raise RuntimeError("隔离演练需要 network_mode: none")
    mounts = {}
    for line in mountinfo.splitlines():
        fields = line.split()
        mounts[fields[4]] = fields[5].split(",")
    for target, flag in (("/app/data", "rw"), ("/notes", "rw"), ("/config", "ro"),
                         ("/run/secrets", "ro")):
        if flag not in mounts.get(target, ()):
            raise RuntimeError(f"挂载或读写模式错误：{target}")


@dataclass(frozen=True)
class Volumes:
    data: Path
    notes: Path
    config: Path
    secrets: Path

    def identity(self):
        file = self.config / "instance-id"
        if not file.is_file() or file.is_symlink():
            raise RuntimeError("缺少独立实例配置")
        value = file.read_text(encoding="ascii").strip()
        if str(UUID(value)) != value or UUID(value).version != 4:
            raise ValueError("实例配置必须为 UUIDv4")
        roots = (self.data, self.notes, self.config, self.secrets)
        if any(root.samefile(other) for i, root in enumerate(roots) for other in roots[:i]):
            raise RuntimeError("挂载目录必须独立")
        for role, root in (("data", self.data), ("notes", self.notes), ("secrets", self.secrets)):
            target = root / ".nas-target"
            if (target.is_symlink() or not target.is_file()
                    or target.read_text(encoding="ascii").strip() != f"{role}:{value}"):
                raise RuntimeError(f"{role} 挂载缺失或实例标识不匹配")
        for root in (self.data, self.notes):
            if root.is_symlink() or not os.access(root, os.R_OK | os.W_OK | os.X_OK):
                raise RuntimeError("挂载目录权限不足")
        return value

    def markers(self, identity):
        return ((self.data / ".nas-volume", "data:" + identity),
                (self.notes / ".nas-volume", "notes:" + identity))

    def check(self, path):
        for marker, expected in self.markers(self.identity()):
            if marker.is_symlink() or not marker.is_file() or marker.read_text() != expected:
                raise RuntimeError("挂载缺失或实例标识不匹配")
        self.check_database(path)
        if shutil.disk_usage(self.data).free == 0:
            raise RuntimeError("数据卷空间不足")

    def check_database(self, path):
        if (path != self.data / DEFAULT_DATABASE.name or path.is_symlink()
                or not path.is_file() or not path.stat().st_size or not os.access(path, os.R_OK | os.W_OK)):
            raise RuntimeError("数据库缺失、路径错误或不可写")

    def provision(self, action):
        markers = self.markers(self.identity())
        if any(p.exists() or p.is_symlink() for p, _ in markers):
            raise RuntimeError("卷已登记，禁止重复初始化")
        path = self.data / DEFAULT_DATABASE.name
        if action == "create":
            if any(p.name != ".nas-target" for root in (self.data, self.notes) for p in root.iterdir()):
                raise RuntimeError("新建需要空数据卷和空笔记卷")
            # Claim the empty directory before another provisioning process can use it.
            with path.open("xb"):
                pass
        elif action == "import-sample":
            self.check_database(path)
            if any((self.data / name).exists() for name in ("ai-private", "runtime", "credentials")):
                raise RuntimeError("样本含本机凭据或运行环境目录")
        else:
            raise ValueError("未知初始化操作")
        with instance_lock(path):
            db = Database(path)
            if action == "create":
                db.initialize()
            db.check()
            for marker, expected in markers:
                with marker.open("x", encoding="ascii") as stream:
                    stream.write(expected)


def run(volumes):
    from control_socket import listen
    from stock_analysis.container_control import ContainerControl

    def check_ready():
        check_container()
        volumes.check(DEFAULT_DATABASE)

    def cancel():
        from stock_analysis.application import _cancel_runtime_work
        _cancel_runtime_work()

    control = ContainerControl(check_ready, cancel)
    signal.signal(signal.SIGTERM, control.terminate)
    signal.signal(signal.SIGINT, control.terminate)
    if stop_pending:
        return
    with listen(control):
        from stock_analysis.http.server import serve
        try:
            serve(8765, nas_check=volumes.check, control=control)
        finally:
            control.finish()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("create", "import-sample", "serve", "check"))
    args = parser.parse_args()
    os.umask(0o077)
    check_container()
    volumes = Volumes(Path("/app/data"), Path("/notes"), Path("/config"), Path("/run/secrets"))
    if args.action == "serve":
        run(volumes)
    elif args.action == "check":
        volumes.check(DEFAULT_DATABASE)
        Database().validate_existing()
    else:
        volumes.provision(args.action)


if __name__ == "__main__":
    main()
