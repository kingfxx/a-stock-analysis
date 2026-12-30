"""DSM host adapter. Only the investment service is replaced."""
import http.client
import json
import os
from pathlib import Path
import re
import ssl
from time import monotonic, sleep
from urllib.parse import urlsplit

from .maintenance_docker import Compose, IMAGE_ID
from .release import IMAGE
from .release_state import write_bytes


def set_reference(content, ref):
    if re.search(r'(?m)^\s*(?:export\s+)?NAS_IMAGE\s*=', content):
        if len(re.findall(r'(?m)^\s*(?:export\s+)?NAS_IMAGE\s*=', content)) != 1:
            raise ValueError('重复 NAS_IMAGE')
        if not re.search(r'(?m)^NAS_IMAGE=[\w./:@-]+$', content):
            raise ValueError('请使用单行 NAS_IMAGE=镜像引用')
        return re.sub(r'(?m)^NAS_IMAGE=.*$', 'NAS_IMAGE=' + ref, content)
    return content.rstrip('\n') + '\nNAS_IMAGE=' + ref + '\n'


class Synology(Compose):
    progress = staticmethod(lambda label: None)
    network_mode = 'host'
    api = '/usr/syno/bin/synowebapi'

    def check_stop(self, item):
        if not os.access(self.api, os.X_OK) or os.geteuid() != 0:
            raise RuntimeError('请用 DSM root 任务执行，需可用的 synowebapi')
        if item['Config'].get('StopTimeout') != 300:
            raise RuntimeError('应用停机宽限期不是预期的 300 秒')

    def stop(self, root, image):
        item = self.inspect_container(root, image)
        if not item or item['Image'] != image:
            raise RuntimeError('停机目标不匹配')
        if not item['State']['Running']:
            return
        self.check_stop(item)
        output = self.run([self.api, '--exec', 'api=SYNO.Docker.Container', 'version=1',
                           'method=stop', 'name="investment-app"'], timeout=330)
        # DSM may prepend a diagnostic line containing a second JSON object.
        match = re.search(r'(?m)^\s*\{', output)
        try:
            result = json.loads(output[match.start():]) if match else {}
        except json.JSONDecodeError:
            result = {}
        if not isinstance(result, dict):
            result = {}
        data = result.get('data')
        name = data.get('name') if isinstance(data, dict) else None
        if name not in (None, '', 'investment-app'):
            raise RuntimeError('DSM 停机回执指向其他容器，暂停维护')
        stopped = self.inspect_container(root, image)
        if not stopped or stopped['Id'] != item['Id'] or stopped['Image'] != image:
            raise RuntimeError('停机期间应用实例变化')
        self.check_exit(stopped)
        if result.get('success') is not True or not name:
            # An unconfirmed DSM response alone cannot establish a clean stop.
            before, after = item['State'], stopped['State']
            if (not before.get('StartedAt') or after.get('StartedAt') != before['StartedAt']
                    or after.get('Running') is not False or after.get('Restarting') is not False
                    or after.get('Dead') is not False or after.get('OOMKilled') is not False
                    or after.get('Pid') != 0 or after.get('Error') != ''):
                raise RuntimeError('DSM 未确认停机且无法核实原进程退出，请检查 status 和容器状态')
            self.progress('DSM 回执未确认，Docker 已核实同一实例正常退出')

    @staticmethod
    def check_exit(item):
        state = item['State']
        if state['Status'] != 'exited' or state['ExitCode'] != 0 or state.get('OOMKilled'):
            raise RuntimeError('应用未正常退出，暂停维护并保留现场')

    def start_original(self, image, identity):
        item = self.inspect_container(self.root, image)
        if not item or item['Id'] != identity or item['Image'] != image:
            raise RuntimeError('原容器已改变，拒绝重启')
        if not item['State']['Running']:
            self.check_exit(item)
            self.run([*self.docker, 'start', identity], timeout=120)

    def __init__(self, folder):
        super().__init__('investment', timeout=600)
        self.env_file = folder / '.env'
        self.template = folder / 'compose.yaml'
        for path in (self.env_file, self.template):
            if not path.is_file() or path.is_symlink():
                raise ValueError(f'需要本地常规文件 {path.name}')
        for key in list(self.env):
            if key.startswith('NAS_'):
                del self.env[key]
        self.base = [*self.docker, 'compose', '-p', self.project, '--env-file', str(self.env_file),
                     '-f', str(self.template)]
        config = json.loads(self.run([*self.base, 'config', '--format', 'json']))
        service = config['services']['investment']
        root = next(m['source'] for m in service['volumes'] if m['target'] == '/app/data')
        self.root = Path(root).parent.resolve(strict=True)
        self.origin = urlsplit(service['environment']['INVESTMENT_NAS_ORIGIN'])
        self.reference = service['image']
        if (self.origin.scheme != 'https' or not self.origin.hostname or self.origin.username
                or service.get('network_mode') != 'host' or service.get('pull_policy') != 'never'
                or service.get('container_name') != 'investment-app'):
            raise ValueError('群晖模板、源地址或拉取策略不符')
        set_reference(self.env_file.read_text(encoding='utf8'), self.reference)
        probe = 'investment-local:config-probe'
        if json.loads(self.compose(self.root, probe, 'config', '--format', 'json'))['services']['investment']['image'] != probe:
            raise ValueError('请先安装支持 NAS_IMAGE 的群晖模板')

    def inspect_container(self, root, image):
        item = super().inspect_container(root, image)
        if item:
            mounts = {m['Destination']: m for m in item['Mounts']}
            if (item['Name'] != '/investment-app' or item['Config']['User'] != '65532:65532'
                    or not item['HostConfig']['ReadonlyRootfs'] or not item['HostConfig']['Tmpfs'].get('/tmp')):
                raise ValueError('应用身份或隔离配置不匹配')
            for suffix, volume in [('auth', 'investment_auth'), ('proxy', 'investment_upstream')]:
                mount = mounts.get('/var/lib/investment-' + suffix, {})
                if mount.get('Name') != volume or not mount.get('RW'):
                    raise ValueError('群晖认证或上游卷不匹配')
        return item

    def pull(self):
        self.progress('开始拉取 nas-stable')
        result = self.run([*self.docker, 'pull', '--platform', 'linux/amd64', IMAGE + ':nas-stable'], timeout=1800,
                          heartbeat=lambda: self.progress('Docker 仍在拉取 nas-stable'))
        digests = re.findall(r'(?m)^Digest: (sha256:[0-9a-f]{64})$', result)
        if len(digests) != 1:
            raise RuntimeError('无法确定 nas-stable 摘要')
        ref = IMAGE + '@' + digests[0]
        image = self.image(ref)
        meta, = json.loads(self.run([*self.docker, 'image', 'inspect', image]))
        labels = meta['Config']['Labels']
        revision = labels.get('org.opencontainers.image.revision', '')
        if (not re.fullmatch('[0-9a-f]{40}', revision)
                or labels.get('org.opencontainers.image.version') != 'sha-' + revision
                or labels.get('org.opencontainers.image.source') != 'https://github.com/' + IMAGE.split('/', 1)[1]):
            raise ValueError('镜像发布身份不符')
        return ref, image

    def retain(self, image):
        if not IMAGE_ID.fullmatch(image):
            raise ValueError('旧镜像标识不符')
        self.run([*self.docker, 'tag', image, 'investment-local:nas-previous'])

    def plan(self, image, *, stopped=False):
        # Running WAL readers use existing sidecars. A stopped DB may need to recreate SHM.
        mount = f'type=bind,src={self.root / "data"},dst=/app/data'
        return json.loads(self.run([*self.docker, 'run', '--rm', '--pull', 'never', '--network', 'none',
                                    '--read-only', '--cap-drop', 'ALL', '--mount',
                                    mount if stopped else mount + ',readonly', image, 'release-plan']))

    def start(self, root, image):
        self.compose(root, image, 'up', '--pull', 'never', '--no-deps', '--force-recreate',
                     '-d', 'investment', timeout=120)

    def persist(self, ref):
        write_bytes(self.env_file, set_reference(self.env_file.read_text(encoding='utf8'), ref).encode())
        self.reference = ref

    def verify(self, image):
        self.wait(self.root, image, 'ready')
        self.progress('业务初始化及启动校验完成')
        until = monotonic() + 60
        while monotonic() < until:
            item = self.inspect_container(self.root, image)
            if not item or item['Image'] != image:
                raise RuntimeError('容器身份变化')
            if item['State']['Health']['Status'] == 'healthy':
                break
            sleep(2)
        else:
            raise RuntimeError('应用健康检查超时')
        self.progress('Docker 健康检查通过')
        conn = http.client.HTTPSConnection(self.origin.hostname, self.origin.port or 443,
                                           timeout=10, context=ssl.create_default_context())
        try:
            conn.request('GET', '/nas/login')
            if conn.getresponse().status != 200:
                raise RuntimeError('HTTPS 入口检查未通过')
        finally:
            conn.close()
        self.progress('HTTPS 登录页检查通过')
