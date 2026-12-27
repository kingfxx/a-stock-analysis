"""Publish audited images and maintain the GHCR history."""
import argparse
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .release import IMAGE, REPO, current_main, release_files, require, trusted_version, verify_bundle
else:
    from release import IMAGE, REPO, current_main, release_files, require, trusted_version, verify_bundle

OWNER, NAME = REPO.split('/')
PACKAGE = f'https://api.github.com/users/{OWNER}/packages/container/{NAME}'
TOKEN_URL = f'https://ghcr.io/token?service=ghcr.io&scope=repository:{REPO}:pull'
SHA_TAG = re.compile(r'sha-[0-9a-f]{40}')
SHA_DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
KEEP_BUILDS = 10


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


def check_public(token):
    status, package = request(PACKAGE, 'Bearer ' + token)
    require(status == 200 and package.get('visibility') == 'public' and package.get('name') == NAME,
            f'expected an existing public GHCR package (HTTP {status}); automatic creation is disabled')
    require((package.get('repository') or {}).get('full_name') == REPO, 'package linked to another repository')


def verify_public_digest(ref, digest):
    status, headers = manifest(ref)
    require(status == 200 and headers.get('Docker-Content-Digest') == digest,
            f'anonymous manifest mismatch for {ref} (HTTP {status})')


def version_tags(version):
    tags = version['metadata']['container']['tags']
    require(isinstance(tags, list) and all(isinstance(tag, str) for tag in tags),
            'invalid GHCR version tags')
    return tags


def prune(token, published_digest):
    """Delete only old SHA-only versions, with a fresh tag check before deletion."""
    check_public(token)
    require(SHA_DIGEST.fullmatch(published_digest), 'invalid published digest')
    auth = 'Bearer ' + token
    versions_url = PACKAGE + '/versions'
    page_size = 100
    builds = []
    seen_ids = set()
    page = 1
    while True:
        status, versions = request(f'{versions_url}?per_page={page_size}&page={page}', auth)
        require(status == 200 and isinstance(versions, list), f'cannot list GHCR versions (HTTP {status})')
        for version in versions:
            version_id, digest = version['id'], version['name']
            require(type(version_id) is int and version_id > 0 and version_id not in seen_ids
                    and SHA_DIGEST.fullmatch(digest), 'unexpected GHCR version identity')
            seen_ids.add(version_id)
            tags = version_tags(version)
            if any(SHA_TAG.fullmatch(tag) for tag in tags):
                created = datetime.fromisoformat(version['created_at'])
                builds.append((created, version_id, digest, tags))
        if len(versions) < page_size:
            break
        page += 1

    old_builds = sorted(builds, reverse=True)[KEEP_BUILDS:]
    candidates = [(version_id, digest) for _, version_id, digest, tags in old_builds
                  if digest != published_digest and all(SHA_TAG.fullmatch(tag) for tag in tags)]
    if not candidates:
        return

    status, headers = manifest('nas-stable')
    stable_digest = headers.get('Docker-Content-Digest', '')
    require(status == 404 or (status == 200 and SHA_DIGEST.fullmatch(stable_digest)),
            f'cannot verify nas-stable before cleanup (HTTP {status})')
    for version_id, digest in candidates:
        if digest == stable_digest:
            continue
        url = f'{versions_url}/{version_id}'
        status, current = request(url, auth)
        require(status == 200 and current['id'] == version_id and current['name'] == digest,
                f'cannot recheck GHCR version {version_id} (HTTP {status})')
        tags = version_tags(current)
        if tags and all(SHA_TAG.fullmatch(tag) for tag in tags):
            status, _ = request(url, auth, 'DELETE')
            require(status == 204, f'cannot delete GHCR version {version_id} (HTTP {status})')
            print(f'Pruned GHCR version {version_id} ({digest})')


def preflight(version, token, auth):
    check_public(token)
    status, body = request(TOKEN_URL)
    require(status == 200 and body.get('token'), 'anonymous pull token unavailable')
    status, headers = manifest(version, auth)
    if status == 200 and version.startswith('sha-'):
        digest = headers.get('Docker-Content-Digest', '')
        require(re.fullmatch('sha256:[0-9a-f]{64}', digest), 'existing SHA digest unavailable')
        return digest
    require(status == 404, f'version exists or lookup failed (HTTP {status})')


def push(tag):
    result = subprocess.check_output(['docker', 'push', tag], text=True)
    matches = re.findall(r'digest: (sha256:[0-9a-f]{64})', result)
    require(len(matches) == 1, 'push did not return a unique digest')
    return matches[0]


def promote(sha, digest, token, auth):
    if not current_main(sha):
        print('Newer main changes detected. Skipping nas-stable.')
        return
    channel = 'nas-stable'
    check_public(token)
    status, headers = manifest(channel, auth)
    require(status in (200, 404), 'cannot inspect nas-stable')
    previous = headers.get('Docker-Content-Digest')
    require(status == 404 or re.fullmatch('sha256:[0-9a-f]{64}', previous or ''), 'invalid previous digest')
    print(f'nas-stable: {previous} -> {digest}', flush=True)
    if previous != digest:
        tag = f'{IMAGE}:{channel}'
        subprocess.run(['docker', 'tag', f'{IMAGE}@{digest}', tag], check=True)
        require(push(tag) == digest, 'channel digest changed, reconcile before deployment')
    status, headers = manifest(channel, auth)
    require(status == 200 and headers.get('Docker-Content-Digest') == digest, 'channel verification failed')
    check_public(token)
    verify_public_digest(channel, digest)


def publish():
    sha, token = os.environ['GITHUB_SHA'], os.environ['GH_TOKEN']
    version = trusted_version()
    require(version == os.environ['VERSION'], 'target changed')
    auth = 'Basic ' + base64.b64encode(f'{OWNER}:{token}'.encode()).decode()
    existing = preflight(version, token, auth)
    tag = f'{IMAGE}:{version}'
    schema = int(os.environ['SCHEMA'])
    release_files(version, sha, 'sha256:' + '0' * 64, schema)
    subprocess.run(['docker', 'login', 'ghcr.io', '-u', OWNER, '--password-stdin'],
                   input=token.encode(), check=True)
    try:
        digest = existing or push(tag)
        check_public(token)
        status, headers = manifest(version, auth)
        require(status == 200 and headers.get('Docker-Content-Digest') == digest, 'registry digest mismatch')
        verify_public_digest(digest, digest)
        with TemporaryDirectory() as anonymous:
            subprocess.run(['docker', 'pull', f'{IMAGE}@{digest}'], check=True,
                           env=dict(os.environ, DOCKER_CONFIG=anonymous))
        if existing:
            ids = subprocess.check_output(['docker', 'image', 'inspect', '--format', '{{.Id}}',
                                           tag, f'{IMAGE}@{digest}'], text=True).splitlines()
            require(len(ids) == 2 and ids[0] == ids[1], 'existing SHA differs from tested image')
        folder = Path(os.environ['RUNNER_TEMP']) / 'nas-release'
        folder.mkdir()
        for name, data in release_files(version, sha, digest, schema).items():
            (folder / name).write_bytes(data)
        verify_bundle(folder, sha, digest, schema)
        if os.environ.get('GITHUB_EVENT_NAME') == 'push' and os.environ.get('GITHUB_REF') == 'refs/heads/main':
            promote(sha, digest, token, auth)
    finally:
        subprocess.run(['docker', 'logout', 'ghcr.io'], check=True)
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as summary:
        print(f'Public SHA or release tag: `{version}`  \nCommit: `{sha}`  \n'
              f'Image: `{IMAGE}@{digest}`  \nSQLite: {schema} · Compose: 1 · linux/amd64  \n'
              'Anonymous digest pull passed. No NAS deployment.', file=summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prune', action='store_true')
    if parser.parse_args().prune:
        manifest_file = Path(os.environ['RUNNER_TEMP']) / 'nas-release' / 'manifest.json'
        published = json.loads(manifest_file.read_bytes())
        prune(os.environ['GH_TOKEN'], published['digest'])
    else:
        publish()
