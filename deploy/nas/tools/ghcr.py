"""Publish only an audited local image, then verify private registry access and package metadata."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .release import IMAGE, REPO, release_files, require, trusted_version, verify_bundle
else:
    from release import IMAGE, REPO, release_files, require, trusted_version, verify_bundle

OWNER, NAME = REPO.split('/')
PACKAGE = f'https://api.github.com/users/{OWNER}/packages/container/{NAME}'
TOKEN_URL = f'https://ghcr.io/token?service=ghcr.io&scope=repository:{REPO}:pull'


def request(url, authorization='', method='GET'):
    headers = {'User-Agent': 'nas-release', 'Accept': 'application/json'}
    if authorization:
        headers['Authorization'] = authorization
    if method == 'HEAD':
        headers['Accept'] = ('application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, '
                             'application/vnd.docker.distribution.manifest.v2+json, '
                             'application/vnd.docker.distribution.manifest.list.v2+json')
    try:
        with urlopen(Request(url, headers=headers, method=method), timeout=30) as response:
            return response.status, json.load(response) if method == 'GET' else response.headers
    except HTTPError as exc:
        return exc.code, {}


def manifest(ref, auth=''):
    status, body = request(TOKEN_URL, auth)
    if status != 200:
        return status, {}
    token = body['token']
    return request(f'https://ghcr.io/v2/{REPO}/manifests/{ref}', 'Bearer ' + token, 'HEAD')


def check_private(token, *, initial=False):
    status, package = request(PACKAGE, 'Bearer ' + token)
    if status == 404 and initial:
        return False
    require(status == 200 and package.get('visibility') == 'private' and package.get('name') == NAME,
            f'private package metadata not confirmed (HTTP {status})')
    require((package.get('repository') or {}).get('full_name') == REPO, 'package linked to another repository')
    return True


def preflight(version, token, auth):
    existing = check_private(token, initial=True)
    status, _ = request(TOKEN_URL)
    require(status in (401, 403), 'anonymous access not denied before publish')
    status, _ = manifest(version, auth)
    require(status == 404 or (not existing and status == 403),
            f'version exists or lookup failed (HTTP {status})')


def publish():
    sha, token = os.environ['GITHUB_SHA'], os.environ['GH_TOKEN']
    version = trusted_version()
    require(version == os.environ['VERSION'], 'target changed')
    auth = 'Basic ' + base64.b64encode(f'{OWNER}:{token}'.encode()).decode()
    preflight(version, token, auth)
    tag = f'{IMAGE}:{version}'
    schema = int(os.environ['SCHEMA'])
    release_files(version, sha, 'sha256:' + '0' * 64, schema)
    subprocess.run(['docker', 'login', 'ghcr.io', '-u', OWNER, '--password-stdin'],
                   input=token.encode(), check=True)
    try:
        result = subprocess.check_output(['docker', 'push', tag], text=True)
        matches = re.findall(r'digest: (sha256:[0-9a-f]{64})', result)
        require(len(matches) == 1, 'push did not return a unique digest')
        digest = matches[0]
        for attempt in range(6):
            if check_private(token, initial=True):
                break
            time.sleep(3)
        else:
            raise RuntimeError('package metadata unavailable after push')
        status, headers = manifest(version, auth)
        require(status == 200 and headers.get('Docker-Content-Digest') == digest, 'registry digest mismatch')
        require(manifest(digest)[0] in (401, 403), 'anonymous access not denied')
        subprocess.run(['docker', 'pull', f'{IMAGE}@{digest}'], check=True)
    finally:
        subprocess.run(['docker', 'logout', 'ghcr.io'], check=True)
    folder = Path(os.environ['RUNNER_TEMP']) / 'nas-release'
    folder.mkdir()
    for name, data in release_files(version, sha, digest, schema).items():
        (folder / name).write_bytes(data)
    verify_bundle(folder, sha, digest, schema)
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as summary:
        print(f'Private SHA or release tag: `{version}`  \nCommit: `{sha}`  \n'
              f'Image: `{IMAGE}@{digest}`  \nSQLite: {schema} · Compose: 1 · linux/amd64  \n'
              'Anonymous access denied. Authenticated digest pull passed. No NAS deployment.', file=summary)


if __name__ == '__main__':
    publish()
