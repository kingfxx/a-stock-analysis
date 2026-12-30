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


AUTH_ROOT = Path("/var/lib/investment-auth")
PROXY_ROOT = Path("/var/lib/investment-proxy")
RELEASE_HOLD = ".nas-release-hold"


def proxy_enabled():
    enabled = os.environ.get("INVESTMENT_NAS_PROXY", "0")
    if enabled not in ("0", "1"):
        raise RuntimeError("NAS 代理模式配置无效")
    return enabled == "1"


def check_container():
    policy = runtime_settings()
    if not policy.isolated or os.geteuid() == 0:
        raise RuntimeError("需要非 root NAS 隔离环境")
    proxy = proxy_enabled()
    check_isolation({p.name for p in Path("/sys/class/net").iterdir()},
                    Path("/proc/self/mountinfo").read_text(), proxy=proxy, collection=policy.collection,
                    models=policy.models)
    if proxy and any(AUTH_ROOT.samefile(directory) for directory in
                     (PROXY_ROOT, Path("/app/data"), Path("/notes"))):
        raise RuntimeError("NAS 认证卷不可与代理、数据库或笔记共享")
    if policy.models:
        from stock_analysis.domains.research.ai.nas_credentials import NAS_AI_ROOT, NasCredentials
        NasCredentials().check()
        if any(NAS_AI_ROOT.samefile(directory) for directory in
               (AUTH_ROOT, PROXY_ROOT, Path('/app/data'), Path('/notes'), Path('/config'), Path('/run/secrets'))):
            raise RuntimeError('NAS AI 凭据卷必须独立')


def check_isolation(interfaces, mountinfo, *, proxy=False, collection=False, models=False):
    if collection or models:
        if not proxy or not interfaces.difference({"lo"}):
            raise RuntimeError("NAS 采集或模型需要 HTTPS 代理和可出网的容器网络")
    elif interfaces != {"lo"}:
        raise RuntimeError("隔离演练需要 network_mode: none")
    mounts = {}
    for line in mountinfo.splitlines():
        fields = line.split()
        mounts[fields[4]] = fields[5].split(",")
    required = [("/app/data", "rw"), ("/notes", "rw"), ("/config", "ro"), ("/run/secrets", "ro")]
    if proxy:
        required.extend(((str(AUTH_ROOT), "rw"), (str(PROXY_ROOT), "rw")))
    if models:
        from stock_analysis.domains.research.ai.nas_credentials import NAS_AI_ROOT
        required.append((str(NAS_AI_ROOT), 'rw'))
    for target, flag in required:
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
        elif action in ("import-sample", "import-snapshot"):
            self.check_database(path)
            if action == "import-sample" and any((self.config / name).exists() or (self.config / name).is_symlink()
                                                 for name in ("migration.json", "migration.sha256")):
                raise RuntimeError("P5 暂存卷必须使用 import-snapshot 校验后登记")
            if any((self.data / name).exists() for name in ("ai-private", "runtime", "credentials")):
                raise RuntimeError("样本含本机凭据或运行环境目录")
        else:
            raise ValueError("未知初始化操作")
        with instance_lock(path):
            db = Database(path)
            if action == "create":
                db.initialize()
            if action == "import-snapshot":
                if __package__:
                    from .migration import check_staged
                else:
                    from migration import check_staged
                check_staged(self.data, self.notes, self.config)
            else:
                db.check()
            for marker, expected in markers:
                with marker.open("x", encoding="ascii") as stream:
                    stream.write(expected)


def run(volumes):
    from control_socket import listen
    from stock_analysis.container_control import ContainerControl
    from stock_analysis.maintenance.nas_upgrade import prepare
    from stock_analysis.maintenance.runtime_activity import activity_counts
    auth_options = {}
    if proxy_enabled():
        from stock_analysis.http.nas_access import NasAccess
        from stock_analysis.infrastructure.nas_auth import NasAuth

        policy = runtime_settings()
        auth = NasAuth(AUTH_ROOT, volumes.identity())
        auth_options = dict(nas_access=NasAccess(os.environ["INVESTMENT_NAS_ORIGIN"], auth,
                                                collection=policy.collection, schedules=policy.schedules,
                                                models=policy.models),
                            proxy_socket=PROXY_ROOT / "http.sock", notes_root=volumes.notes)

    if os.getenv("INVESTMENT_XUEQIU") == "1":
        from stock_analysis.domains.xueqiu.profile_guard import check_mount
        try:
            check_mount()
        except (ValueError, OSError):
            print("雪球专用目录未就绪，请在采集管理检查挂载和权限", file=sys.stderr)

    def check_ready():
        check_container()
        volumes.check(DEFAULT_DATABASE)

    def cancel():
        from stock_analysis.application import _cancel_runtime_work
        _cancel_runtime_work()

    marker = volumes.config / RELEASE_HOLD
    control = ContainerControl(check_ready, cancel, release_held=lambda: os.path.lexists(marker),
                               prepare_release=lambda db: prepare(db, marker, volumes.identity()),
                               activity_counts=lambda: activity_counts(Database()))
    signal.signal(signal.SIGTERM, control.terminate)
    signal.signal(signal.SIGINT, control.terminate)
    if stop_pending:
        return
    with listen(control):
        from stock_analysis.http.server import serve
        try:
            serve(8765, nas_check=volumes.check, control=control, **auth_options)
        finally:
            control.finish()


def provision_admin(volumes, reset):
    from getpass import getpass
    from stock_analysis.infrastructure.nas_auth import provision

    if not proxy_enabled() or not sys.stdin.isatty():
        raise RuntimeError("管理员设置需要启用代理配置并使用本地终端")
    with instance_lock(DEFAULT_DATABASE):
        volumes.check(DEFAULT_DATABASE)
        password = getpass("NAS 管理员密码：")
        if password != getpass("再次输入密码："):
            raise ValueError("两次输入的密码不一致")
        provision(AUTH_ROOT, volumes.identity(), password, reset=reset)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("create", "import-sample", "import-snapshot", "serve", "check", "release-info",
                                           "release-check", "release-plan",
                                           "auth-init", "auth-reset", "ai-import"))
    args = parser.parse_args()
    os.umask(0o077)
    if args.action in ("release-info", "release-plan"):
        import json
        from stock_analysis.maintenance.nas_upgrade import inspect_database, release_info

        if not runtime_settings().isolated:
            raise RuntimeError("需要 NAS 镜像")
        print(json.dumps(release_info() if args.action == "release-info" else inspect_database(Database())))
        return
    check_container()
    volumes = Volumes(Path("/app/data"), Path("/notes"), Path("/config"), Path("/run/secrets"))
    if args.action == "serve":
        run(volumes)
    elif args.action == "check":
        volumes.check(DEFAULT_DATABASE)
        Database().validate_existing()
    elif args.action == "release-check":
        from control_socket import query as control_query

        if control_query("prepared"):
            raise RuntimeError("候选服务未处于可核验的冻结状态")
        volumes.check(DEFAULT_DATABASE)
        Database().check()
    elif args.action in ("auth-init", "auth-reset"):
        provision_admin(volumes, args.action == "auth-reset")
    elif args.action == 'ai-import':
        from stock_analysis.domains.research.ai.nas_credentials import MAX_CREDENTIAL_BYTES, NasCredentials
        if not runtime_settings().models or sys.stdin.isatty():
            parser.exit(1, '启用 NAS 模型后，通过授权工具的标准输入导入。\n')
        with instance_lock(DEFAULT_DATABASE):
            volumes.check(DEFAULT_DATABASE)
            payload = sys.stdin.buffer.read(MAX_CREDENTIAL_BYTES + 1)
            try:
                if len(payload) > MAX_CREDENTIAL_BYTES:
                    raise ValueError('size')
                NasCredentials().import_session(payload)
            except (ValueError, OSError, OverflowError):
                parser.exit(1, '授权凭据导入失败，请检查套餐授权和私有挂载权限。\n')
        print('已导入 NAS ChatGPT 授权。', flush=True)
    else:
        volumes.provision(args.action)


if __name__ == "__main__":
    main()
