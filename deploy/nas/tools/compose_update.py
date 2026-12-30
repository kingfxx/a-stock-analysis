"""Validate an optional site template against the active Compose model."""
import hashlib
import json
import re

from .maintenance_docker import CHROMIUM_MODE, check_xueqiu_security, seccomp_options
from .release_state import write_bytes
from .xueqiu_init import check_credentials


def digest(payload, docker):
    return hashlib.sha256(payload + b'\0' + docker.env_file.read_bytes()).hexdigest()


def fingerprint(docker):
    return digest(docker.template.read_bytes(), docker)


def staged(docker):
    return docker.template.with_name('compose.next.yaml')


def render(docker, path, image=None, overlay=None):
    command = [*docker.base[:-1], str(path)]
    env = docker.env.copy()
    if image:
        env.update(NAS_ROOT=str(docker.root), NAS_IMAGE=image)
    if overlay:
        folder = docker.template.parent
        name = 'compose.xueqiu-compat.yaml' if overlay == 'compat' else 'compose.xueqiu.yaml'
        command.extend(['-f', str(folder / name)])
        env['XUEQIU_SECCOMP'] = str(folder / 'test/xueqiu-seccomp.json')
    return json.loads(docker.run([*command, 'config', '--format', 'json'], env=env))


def normalize_mounts(model):
    # Compose 2.20 can reorder mounts when merging service definitions.
    for service in model['services'].values():
        mounts = service.get('volumes', [])
        targets = [mount['target'] for mount in mounts]
        if len(set(targets)) != len(targets):
            raise ValueError('Compose 挂载目标重复')
        mounts.sort(key=lambda mount: mount['target'])


def validate(current, candidate):
    normalize_mounts(current)
    normalize_mounts(candidate)
    # Only the trusted overlay can contribute this redundant security flag.
    expected = current['services']['investment'].get('security_opt', [])
    flag = 'no-new-privileges:true'
    if expected[:2] == [flag, flag]:
        del expected[1]
    old = current['services']['investment']
    new = candidate['services']['investment']
    for key, pattern in [('max-size', r'[1-9][0-9]?m'), ('max-file', r'[1-9]')]:
        options = new.get('logging', {}).get('options', {})
        previous = old.get('logging', {}).get('options', {})
        if options.get(key) != previous.get(key):
            if key not in previous or not re.fullmatch(pattern, str(options.get(key))):
                raise ValueError('日志轮转设置超出范围')
            previous[key] = options[key]
    if current != candidate:
        raise ValueError('待升级 Compose 含未授权变更')


def preflight(docker, ref):
    path = staged(docker)
    if path.is_symlink() or not path.is_file():
        raise ValueError('待升级 Compose 必须是常规文件')
    change = dict(old=fingerprint(docker), new=digest(path.read_bytes(), docker))
    for image in (None, ref, 'investment-local:config-probe'):
        current = render(docker, docker.template, image)
        candidate = render(docker, path, image)
        previous = current['services']['investment']['environment']
        new = candidate['services']['investment']['environment']
        mode = new.get(CHROMIUM_MODE, 'sandbox')
        activate = new.get('INVESTMENT_XUEQIU') == '1' and previous.get('INVESTMENT_XUEQIU') != '1'
        switch_mode = (previous.get('INVESTMENT_XUEQIU') == new.get('INVESTMENT_XUEQIU') == '1'
                       and previous.get(CHROMIUM_MODE, 'sandbox') == 'sandbox' and mode == 'compat')
        if activate:
            policy = docker.template.parent / 'test/xueqiu-seccomp.json'
            directory = docker.root / 'secrets/xueqiu'
            if not directory.is_dir() or directory.is_symlink():
                raise ValueError('请先初始化雪球专用目录')
            if mode == 'sandbox' and (not policy.is_file() or policy.is_symlink()):
                raise ValueError('请先安装雪球 seccomp 策略')
            current = render(docker, docker.template, image, overlay=mode)
            if mode == 'sandbox' and CHROMIUM_MODE in new:
                current['services']['investment']['environment'][CHROMIUM_MODE] = 'sandbox'
        elif switch_mode:
            service = current['services']['investment']
            options = service.get('security_opt', [])
            if len(seccomp_options(options)) != 1 or 'unconfined' in seccomp_options(options):
                raise ValueError('原雪球 seccomp 策略不匹配')
            options[:] = [option for option in options if not seccomp_options([option])]
            previous[CHROMIUM_MODE] = 'compat'
        validate(current, candidate)
        if change.setdefault('activate', activate or switch_mode) != (activate or switch_mode):
            raise ValueError('雪球开关随镜像变化')
    if change['old'] != fingerprint(docker) or change['new'] != digest(path.read_bytes(), docker):
        raise RuntimeError('预检期间配置变化')
    return change


def check_runtime(docker, path, ref, image):
    """Probe before freezing, without the service's mounts, credentials or network."""
    model = render(docker, path, ref)
    service = model['services']['investment']
    options = service.get('security_opt', [])
    policies = seccomp_options(options)
    if policies:
        engine = json.loads(docker.run([*docker.docker, 'info', '--format', '{{json .SecurityOptions}}']))
        if not any(option.split(',')[0] in ('seccomp', 'name=seccomp') for option in engine or []):
            raise ValueError('Docker 宿主未启用 seccomp。群晖请使用雪球 Chromium 兼容模式')
    environment = service['environment']
    if environment.get('INVESTMENT_XUEQIU') != '1':
        return
    mode = environment.get(CHROMIUM_MODE, 'sandbox')
    check_xueqiu_security(mode, options, user=service.get('user'), read_only=service.get('read_only'),
                          cap_drop=service.get('cap_drop', []), cap_add=service.get('cap_add'),
                          privileged=service.get('privileged'))
    check_credentials(docker.root / 'secrets/xueqiu')
    arguments = [item for option in options for item in ('--security-opt', option)]
    docker.run([*docker.docker, 'run', '--rm', '--pull', 'never', '--network', 'none',
                '--read-only', '--cap-drop', 'ALL', '--user', '65532:65532', *arguments,
                '--tmpfs', '/tmp:rw,nosuid,nodev,size=256m,mode=1777',
                '--env', 'INVESTMENT_MODE=nas', '--env', f'{CHROMIUM_MODE}={mode}',
                '--entrypoint', 'python', image, '-c',
                'from stock_analysis.domains.xueqiu.browser import probe_chromium; probe_chromium()'])


def backup(docker, work, state):
    payload = docker.template.read_bytes()
    if digest(payload, docker) != state['compose_change']['old']:
        raise RuntimeError('原配置变化')
    write_bytes(work / (state['run'] + '.compose.yaml'), payload)


def staged_payload(docker, change):
    path = staged(docker)
    if path.is_symlink() or not path.is_file():
        raise RuntimeError('待升级配置变化')
    payload = path.read_bytes()
    if digest(payload, docker) != change['new'] or fingerprint(docker) != change['old']:
        raise RuntimeError('待升级配置变化')
    return payload


def switch(docker, change):
    write_bytes(docker.template, staged_payload(docker, change))


def original(docker, work, state):
    change = state['compose_change']
    path = work / (state['run'] + '.compose.yaml')
    payload = path.read_bytes()
    if (path.is_symlink() or digest(payload, docker) != change['old']
            or fingerprint(docker) not in (change['old'], change['new'])):
        raise RuntimeError('配置或备份不匹配，保留现场')
    return payload
