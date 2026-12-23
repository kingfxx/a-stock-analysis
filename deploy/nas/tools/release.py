"""Validate a GitHub release target and bind a sanitized Compose bundle to a digest."""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

REPO = 'kingfxx/a-stock-analysis'
IMAGE = f'ghcr.io/{REPO}'
SOURCE = f'https://github.com/{REPO}'
NAS = Path(__file__).resolve().parents[1]
NUMBER = r'(?:0|[1-9][0-9]*)'
VERSION = re.compile(rf'v{NUMBER}\.{NUMBER}\.{NUMBER}')
COMPOSE_VERSION = 1


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_version(version, sha):
    require(re.fullmatch('[0-9a-f]{40}', sha), 'invalid commit')
    require(len(version) <= 128 and (version == 'sha-' + sha or VERSION.fullmatch(version)),
            'invalid version')


def target(event, ref, sha, payload):
    require(payload['repository']['full_name'] == REPO and not payload['repository']['fork'],
            'unexpected repository')
    if event == 'workflow_dispatch':
        require(ref == 'refs/heads/main', 'manual builds require main')
        version = 'sha-' + sha
    elif event == 'push':
        require(ref.startswith('refs/tags/') and payload.get('created') is True
                and payload.get('deleted') is False and payload.get('forced') is False,
                'only new release tags are allowed')
        version = ref.removeprefix('refs/tags/')
        require(VERSION.fullmatch(version), 'expected vX.Y.Z')
    else:
        raise ValueError('unsupported event')
    validate_version(version, sha)
    return version


def trusted_version():
    sha = os.environ['GITHUB_SHA']
    event = os.environ['GITHUB_EVENT_NAME']
    payload = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
    version = target(event, os.environ['GITHUB_REF'], sha, payload)
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    require(head == sha, 'checkout does not match event')
    subprocess.run(['git', 'merge-base', '--is-ancestor', head, 'refs/remotes/origin/main'], check=True)
    if event == 'push':
        tagged = subprocess.check_output(['git', 'rev-parse', f'refs/tags/{version}^{{commit}}'], text=True)
        require(tagged.strip() == head, 'tag moved')
    return version


def release_files(version, sha, digest, schema):
    validate_version(version, sha)
    require(re.fullmatch('sha256:[a-f0-9]{64}', digest), 'invalid registry digest')
    require(type(schema) is int and schema > 0, 'invalid database version')
    ref = f'{IMAGE}@{digest}'
    compose = (NAS / 'compose.yaml').read_text(encoding='utf-8')
    example = (NAS / '.env.example').read_text(encoding='utf-8')
    require(example.startswith('NAS_IMAGE=investment-local:isolated\n'), 'unexpected example')
    example = 'NAS_IMAGE=' + ref + '\n' + example.split('\n', 1)[1]
    files = {'compose.yaml': compose.encode(), '.env.example': example.encode()}
    manifest = {
        'repository': REPO, 'source': SOURCE, 'revision': sha, 'version': version,
        'image': ref, 'digest': digest, 'platform': 'linux/amd64', 'compose_version': COMPOSE_VERSION,
        'database': {'min': schema, 'max': schema},
        'rollback': 'Only use a verified compatible previous digest and matching template. '
                    'Preserve newer writes. Never overwrite the database automatically.',
        'files': {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
    }
    files['manifest.json'] = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
    return files


def verify_bundle(folder, sha, digest, schema, current=None):
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    expected = release_files(manifest['version'], sha, digest, schema)
    require({p.name for p in folder.iterdir()} == set(expected), 'unexpected bundle files')
    for name, content in expected.items():
        path = folder / name
        require(not path.is_symlink() and path.read_bytes() == content, f'untrusted file: {name}')
    if current:
        diff = difflib.unified_diff(current.read_text(encoding='utf-8').splitlines(),
                                    expected['compose.yaml'].decode().splitlines(),
                                    'current compose.yaml', 'release compose.yaml', lineterm='')
        for line in diff:
            print(line)
    print(manifest['image'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('target')
    check = commands.add_parser('verify')
    check.add_argument('folder', type=Path)
    check.add_argument('--revision', required=True)
    check.add_argument('--digest', required=True)
    check.add_argument('--schema', required=True, type=int)
    check.add_argument('--current-compose', type=Path)
    args = parser.parse_args()
    if args.action == 'target':
        print('version=' + trusted_version())
    else:
        verify_bundle(args.folder, args.revision, args.digest, args.schema, args.current_compose)
