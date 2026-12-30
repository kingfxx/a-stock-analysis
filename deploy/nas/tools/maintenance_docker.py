"""Fixed local Compose and lifecycle commands for NAS maintenance."""
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep


IMAGE_ID = re.compile(r'sha256:[a-f0-9]{64}')
PINNED_IMAGE = re.compile(r'[a-z0-9][a-z0-9./:_-]*@sha256:[a-f0-9]{64}')
NAS = Path(__file__).resolve().parents[1]


def engine_path(value):
    path = value.replace('\\', '/')
    drive = re.fullmatch(r'(?:/run/desktop/mnt/host/|/host_mnt/)([a-zA-Z])(/.*)', path)
    if drive:
        path = drive[1] + ':' + drive[2]
    return os.path.normcase(os.path.normpath(path))


class Compose:
    network_mode = 'none'

    def __init__(self, project, *, proxy=False, timeout=60):
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,62}', project):
            raise ValueError('Compose 项目名无效')
        self.project = project
        self.timeout = timeout
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('COMPOSE_') and key not in ('DOCKER_HOST', 'DOCKER_CONTEXT')}
        self.env.update(COMPOSE_DISABLE_ENV_FILE='1', COMPOSE_ANSI='never',
                        NAS_UID=os.environ.get('NAS_UID', '65532'), NAS_GID=os.environ.get('NAS_GID', '65532'))
        context = self.run(['docker', 'context', 'show'])
        endpoint = self.run(['docker', 'context', 'inspect', context, '--format', '{{.Endpoints.docker.Host}}'])
        if not endpoint.startswith(('npipe:', 'unix:')):
            raise ValueError('P7 工具需要本机 Docker socket')
        self.docker = ['docker', '--context', context]
        self.templates = [NAS / 'test' / 'compose.yaml']
        if proxy:
            self.templates.extend([NAS / 'test' / 'compose.proxy.yaml', NAS / 'test' / 'nginx.local.conf'])
        self.base = [*self.docker, 'compose', '-p', self.project]
        for path in self.templates:
            if path.suffix == '.yaml':
                self.base.extend(['-f', str(path)])

    def run(self, command, *, env=None, timeout=40, optional=False):
        try:
            result = subprocess.run(command, env=env or self.env, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('Docker 操作超时，请查看发布状态') from exc
        if result.returncode:
            if optional:
                return None
            detail = (result.stderr or result.stdout).decode('utf-8', errors='replace').strip().splitlines()
            raise RuntimeError(detail[-1] if detail else 'Docker 操作失败')
        return result.stdout.decode('utf-8', errors='replace').strip()

    def compose(self, root, image, *args, timeout=40, optional=False):
        env = dict(self.env, NAS_ROOT=str(root), NAS_IMAGE=image)
        return self.run([*self.base, *args], env=env, timeout=timeout, optional=optional)

    def inspect_container(self, root, image):
        ids = self.compose(root, image, 'ps', '--all', '--quiet', 'investment').split()
        if not ids:
            return None
        if len(ids) != 1:
            raise ValueError('项目存在多个应用实例')
        inspected, = json.loads(self.run([*self.docker, 'container', 'inspect', ids[0]]))
        mounts = {m['Destination']: m for m in inspected['Mounts']}
        for role, destination, writable in (('data', '/app/data', True), ('notes', '/notes', True),
                                             ('config', '/config', False), ('secrets', '/run/secrets', False)):
            mount = mounts.get(destination, {})
            if (mount.get('Type') != 'bind' or mount.get('RW') != writable
                    or engine_path(mount.get('Source', '')) != engine_path((root / role).as_posix())):
                raise ValueError(f'运行实例的 {role} 挂载与预期不一致')
        if 'INVESTMENT_XUEQIU=1' in inspected['Config'].get('Env', []):
            mount = mounts.get('/var/lib/investment-xueqiu', {})
            if (mount.get('Type') != 'bind' or not mount.get('RW')
                    or engine_path(mount.get('Source', '')) != engine_path((root / 'secrets/xueqiu').as_posix())
                    or not any(opt.startswith('seccomp=') for opt in inspected['HostConfig'].get('SecurityOpt') or [])):
                raise ValueError('雪球挂载或沙箱策略不匹配')
        if inspected['HostConfig']['NetworkMode'] != self.network_mode:
            raise ValueError('应用实例网络模式不匹配')
        return inspected

    def image(self, ref, *, require_pin=True):
        if require_pin and not (IMAGE_ID.fullmatch(ref) or PINNED_IMAGE.fullmatch(ref)):
            raise ValueError('需要本机镜像 ID 或固定仓库摘要')
        image, = json.loads(self.run([*self.docker, 'image', 'inspect', ref]))
        if image['Os'] != 'linux' or image['Architecture'] != 'amd64':
            raise ValueError('需要 Linux amd64 镜像')
        return image['Id']

    def check_template(self, root, container):
        config_hash = self.compose(root, container['Config']['Image'], 'config', '--hash', 'investment').split()
        if config_hash != ['investment', container['Config']['Labels'].get('com.docker.compose.config-hash')]:
            raise ValueError('运行实例和当前 Compose 配置不匹配')

    def info(self, image):
        info = json.loads(self.run([*self.docker, 'run', '--rm', '--pull', 'never', '--network', 'none',
                                    '--read-only', '--cap-drop', 'ALL', '--entrypoint', 'python', image,
                                    '/app/nas.py', 'release-info']))
        if info.get('protocol') not in (1, 2) or type(info.get('schema')) is not int or info['schema'] < 1:
            raise ValueError('镜像不支持 P7 安全发布协议')
        return info

    def control(self, root, image, action, *, optional=False):
        return self.compose(root, image, 'exec', '-T', 'investment', 'python', '/app/nas.py', action,
                            timeout=50 if action == 'freeze' else 8, optional=optional)

    def wait(self, root, image, action):
        deadline = monotonic() + self.timeout
        while monotonic() < deadline:
            container = self.inspect_container(root, image)
            if not container or not container['State']['Running'] or container['Image'] != image:
                raise RuntimeError('应用容器退出或镜像身份不符')
            if self.network_mode == 'host' and action == 'prepared' and container['RestartCount']:
                raise RuntimeError('候选容器意外重启，请核对升级记录')
            if self.control(root, image, action, optional=True) == 'ok':
                return
            sleep(.4)
        raise RuntimeError(f'应用未通过 {action} 检查')

    def stop(self, root, image):
        container = self.inspect_container(root, image)
        if not container:
            return
        if container['Image'] != image:
            raise ValueError('运行镜像与发布日志不匹配')
        if container['State']['Running']:
            self.compose(root, image, 'stop', 'investment', timeout=330)
            container = self.inspect_container(root, image)
            if container and (container['State']['Running'] or container['State']['ExitCode'] == 137):
                raise RuntimeError('应用未正常停止，保留现场')

    def start(self, root, image):
        self.compose(root, image, 'up', '--pull', 'never', '--no-deps', '-d', 'investment', timeout=80)

    def register_restore(self, root, image):
        self.compose(root, image, 'run', '--pull', 'never', '--no-deps', '--rm', '-T', 'investment',
                     'import-snapshot', timeout=120)
