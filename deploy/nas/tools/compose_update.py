"""Validate an optional site template against the active Compose model."""
import hashlib
import json
import re

from .release_state import write_bytes


def digest(payload, docker):
    return hashlib.sha256(payload + b'\0' + docker.env_file.read_bytes()).hexdigest()


def fingerprint(docker):
    return digest(docker.template.read_bytes(), docker)


def staged(docker):
    return docker.template.with_name('compose.next.yaml')


def render(docker, path, image=None, overlay=False):
    command = [*docker.base[:-1], str(path)]
    env = docker.env.copy()
    if image:
        env.update(NAS_ROOT=str(docker.root), NAS_IMAGE=image)
    if overlay:
        folder = docker.template.parent
        command.extend(['-f', str(folder / 'compose.xueqiu.yaml')])
        env['XUEQIU_SECCOMP'] = str(folder / 'test/xueqiu-seccomp.json')
    return json.loads(docker.run([*command, 'config', '--format', 'json'], env=env))


def validate(current, candidate):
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
        def enabled(model):
            return model['services']['investment']['environment'].get('INVESTMENT_XUEQIU') == '1'
        activate = enabled(candidate) and not enabled(current)
        if activate:
            policy = docker.template.parent / 'test/xueqiu-seccomp.json'
            directory = docker.root / 'secrets/xueqiu'
            if (not policy.is_file() or policy.is_symlink()
                    or not directory.is_dir() or directory.is_symlink()):
                raise ValueError('请先安装雪球策略并初始化专用目录')
            current = render(docker, docker.template, image, overlay=True)
        validate(current, candidate)
        if change.setdefault('activate', activate) != activate:
            raise ValueError('雪球开关随镜像变化')
    if change['old'] != fingerprint(docker) or change['new'] != digest(path.read_bytes(), docker):
        raise RuntimeError('预检期间配置变化')
    return change


def backup(docker, work, state):
    payload = docker.template.read_bytes()
    if digest(payload, docker) != state['compose_change']['old']:
        raise RuntimeError('原配置变化')
    write_bytes(work / (state['run'] + '.compose.yaml'), payload)


def switch(docker, change):
    path = staged(docker)
    payload = path.read_bytes()
    if path.is_symlink() or digest(payload, docker) != change['new'] or fingerprint(docker) != change['old']:
        raise RuntimeError('待升级配置变化')
    write_bytes(docker.template, payload)


def original(docker, work, state):
    change = state['compose_change']
    path = work / (state['run'] + '.compose.yaml')
    payload = path.read_bytes()
    if (path.is_symlink() or digest(payload, docker) != change['old']
            or fingerprint(docker) not in (change['old'], change['new'])):
        raise RuntimeError('配置或备份不匹配，保留现场')
    return payload
