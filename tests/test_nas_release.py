"""No registry, secrets, GitHub runner or local Docker required."""
import json
from types import SimpleNamespace

import pytest

from deploy.nas.tools import ghcr, release

SHA = '1' * 40
DIGEST = 'sha256:' + '2' * 64
TAG = 'sha-' + SHA
EVENT = dict(repository=dict(full_name=release.REPO, fork=False), created=True, deleted=False, forced=False)
PUBLIC = dict(name=ghcr.NAME, visibility='public', repository=dict(full_name=release.REPO))


def test_release_target():
    assert release.target('workflow_dispatch', 'refs/heads/main', SHA, EVENT) == TAG
    assert release.target('push', 'refs/tags/v0.12.3', SHA, EVENT) == 'v0.12.3'
    ref = 'refs/heads/main'
    payload = dict(EVENT, ref=ref, created=False, after=SHA)
    assert release.target('push', ref, SHA, payload) == TAG
    for changes in (dict(forced=True), dict(deleted=True), dict(after='2' * 40), dict(ref='refs/heads/test')):
        with pytest.raises(ValueError):
            release.target('push', ref, SHA, {**payload, **changes})


def test_stale_main_never_promotes(monkeypatch):
    monkeypatch.setattr(ghcr, 'current_main', lambda _: False)
    monkeypatch.setattr(ghcr, 'request', pytest.fail)
    ghcr.promote(SHA, DIGEST, 'fake', 'fake')


def test_prune_paginates_and_rechecks_before_deleting(monkeypatch):
    def version(number, *extra_tags, sha=True):
        tags = [f'sha-{number:040x}'] if sha else []
        return {
            'id': number, 'name': f'sha256:{number:064x}',
            'created_at': f'2026-12-01T00:{number // 60:02d}:{number % 60:02d}Z',
            'metadata': {'container': {'tags': tags + list(extra_tags)}},
        }

    latest = [version(i) for i in range(10, 20)]
    old = [
        version(9), version(8, 'v1.2.3'), version(7, 'nas-stable'),
        version(6, 'custom'), version(5), version(4), version(3), version(2),
        version(1, 'v1.0.0', sha=False),
    ]
    untagged = [version(i, sha=False) for i in range(20, 109)]
    deleted = []

    def request(url, auth, method='GET'):
        assert auth == 'Bearer token'
        if url == ghcr.PACKAGE:
            return 200, PUBLIC
        if url.endswith('?per_page=100&page=1'):
            return 200, [*untagged, *latest, old[0]]
        if url.endswith('?per_page=100&page=2'):
            return 200, old[1:]
        version_id = int(url.rsplit('/', 1)[1])
        if method == 'DELETE':
            deleted.append(version_id)
            return 204, {}
        if version_id == 4:
            return 200, version(4, 'v1.5.0')
        assert version_id in (9, 2)
        return 200, version(version_id)

    monkeypatch.setattr(ghcr, 'request', request)
    monkeypatch.setattr(ghcr, 'manifest', lambda ref: (200, {'Docker-Content-Digest': version(3)['name']}))
    ghcr.prune('token', version(5)['name'])
    assert deleted == [9, 2]


def test_review_blocks_edited_migrations_and_undeclared_startup(monkeypatch):
    paths = iter([b'previous.sql', b'', 'stock_analysis/runtime.py', b'',
                  'stock_analysis/runtime.py\n' + release.UPGRADE_REVIEW])
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: next(paths))
    with pytest.raises(ValueError, match='published migrations'):
        release.review_upgrade(SHA, SHA)
    with pytest.raises(ValueError, match='review startup'):
        release.review_upgrade(SHA, SHA)
    release.review_upgrade(SHA, SHA)


def test_upgrade_review_retriggers_image_build(tmp_path, monkeypatch):
    monkeypatch.setattr(release, 'NAS', tmp_path / 'deploy' / 'nas')
    rules = tmp_path / release.CONTEXT_RULES
    rules.parent.mkdir(parents=True)
    rules.write_text('**\n!stock_analysis/**/*.py\n')

    def diff(command):
        assert command[:6] == ['git', 'diff', '--quiet', 'before', SHA, '--']
        assert release.UPGRADE_REVIEW in command[6:]
        assert ':(top,glob)stock_analysis/**/*.py' in command[6:]
        assert not any('docs/xueqiu-heat.md' in item for item in command)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(release.subprocess, 'run', diff)
    assert release.image_changed('before', SHA)


def test_channel_promotion_checks_exact_digest(monkeypatch):
    monkeypatch.setattr(ghcr, 'current_main', lambda _: True)
    monkeypatch.setattr(ghcr, 'check_public', lambda _: None)
    monkeypatch.setattr(ghcr, 'subprocess', SimpleNamespace(run=lambda *a, **kw: None))
    results = iter([(404, {}), (200, {'Docker-Content-Digest': DIGEST}), (200, {'Docker-Content-Digest': DIGEST}), (404, {})])
    monkeypatch.setattr(ghcr, 'manifest', lambda *a: next(results))
    monkeypatch.setattr(ghcr, 'push', lambda _: DIGEST)
    ghcr.promote(SHA, DIGEST, 'fake', 'fake')
    monkeypatch.setattr(ghcr, 'push', lambda _: 'sha256:' + '4' * 64)
    with pytest.raises(ValueError, match='channel digest'):
        ghcr.promote(SHA, DIGEST, 'fake', 'fake')


@pytest.mark.parametrize('event,ref', [
    ('push', 'refs/heads/main'), ('pull_request', 'refs/tags/v1.0.0'),
    ('workflow_dispatch', 'refs/heads/test'), ('workflow_dispatch', 'refs/tags/v1.2.3'),
    *[('push', 'refs/tags/' + name) for name in
      ('latest', 'v1', 'v1.2.3-rc1', 'v1.01.0', 'v1.0.0+dev', 'v1.0.0\nbad', TAG)]])
def test_untrusted_triggers(event, ref):
    with pytest.raises(ValueError):
        release.target(event, ref, SHA, EVENT)


@pytest.mark.parametrize('override', [dict(forced=True), dict(created=False), dict(deleted=True),
                                      dict(repository=dict(full_name='other/fork', fork=True))])
def test_no_retag_or_fork(override):
    with pytest.raises(ValueError):
        release.target('push', 'refs/tags/v1.0.0', SHA, {**EVENT, **override})


def test_commit_must_be_on_main(tmp_path, monkeypatch):
    event = tmp_path / 'event.json'
    event.write_text(json.dumps(EVENT))
    for key, value in dict(SHA=SHA, EVENT_NAME='workflow_dispatch', EVENT_PATH=str(event), REF='refs/heads/main').items():
        monkeypatch.setenv('GITHUB_' + key, value)
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: SHA)
    def unrelated(cmd, check):
        assert cmd == ['git','merge-base','--is-ancestor',SHA,'refs/remotes/origin/main'] and check
        raise release.subprocess.CalledProcessError(1, cmd)
    monkeypatch.setattr(release.subprocess, 'run', unrelated)
    with pytest.raises(release.subprocess.CalledProcessError):
        release.trusted_version()


@pytest.mark.parametrize('trigger,expected', [
    ('main-without-image-change', ''),
    ('main-with-image-change', TAG),
    ('manual', TAG),
    ('release-tag', 'v1.2.3'),
])
def test_build_target_gate(tmp_path, monkeypatch, trigger, expected):
    before = '2' * 40
    ref = 'refs/tags/v1.2.3' if trigger == 'release-tag' else 'refs/heads/main'
    event_name = 'workflow_dispatch' if trigger == 'manual' else 'push'
    event = tmp_path / 'event.json'
    event.write_text(json.dumps(dict(EVENT, ref=ref, after=SHA, before=before,
                                     created=trigger == 'release-tag')))
    for key, value in dict(SHA=SHA, EVENT_NAME=event_name, EVENT_PATH=str(event), REF=ref).items():
        monkeypatch.setenv('GITHUB_' + key, value)
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: SHA)
    monkeypatch.setattr(release.subprocess, 'run', lambda *a, **kw: None)
    monkeypatch.setattr(release, 'review_upgrade', lambda *a: None)

    def image_changed(base, head):
        assert trigger.startswith('main-') and (base, head) == (before, SHA)
        return trigger == 'main-with-image-change'

    monkeypatch.setattr(release, 'image_changed', image_changed)
    assert release.trusted_version(skip_unchanged=True) == expected


def test_pinned_bundle_and_diff(tmp_path, capsys):
    current = tmp_path / 'before'
    current.write_text('network_mode: bridge\n')
    folder = tmp_path / 'bundle'
    folder.mkdir()
    for name, data in release.release_files(TAG, SHA, DIGEST, 66).items():
        (folder / name).write_bytes(data)
    release.verify_bundle(folder, SHA, DIGEST, 66, current)
    assert '-network_mode: bridge' in capsys.readouterr().out
    assert (folder / '.env.example').read_text().startswith(f'NAS_IMAGE={release.IMAGE}@{DIGEST}\n')
    for args in [('2'*40, DIGEST, 66), (SHA, 'sha256:' + '3'*64, 66), (SHA, DIGEST, 65)]:
        with pytest.raises(ValueError):
            release.verify_bundle(folder, *args)
    for name in ('compose.yaml', 'manifest.json', '.env.example'):
        file = folder / name
        before = file.read_bytes()
        file.write_bytes(before + b' ')
        with pytest.raises(ValueError):
            release.verify_bundle(folder, SHA, DIGEST, 66)
        file.write_bytes(before)
    (folder / '.env').touch()
    with pytest.raises(ValueError):
        release.verify_bundle(folder, SHA, DIGEST, 66)


@pytest.mark.parametrize('package,anonymous,lookup', [
    ((200, {**PUBLIC, 'visibility': 'private'}),200,404),
    ((200, {**PUBLIC, 'repository': None}),200,404),
    ((500, {}),200,404), ((200, PUBLIC),403,404), ((200, PUBLIC),200,200),
    ((200, PUBLIC),200,403), ((404, {}),403,200), ((404, {}),500,404)])
def test_publish_refuses_uncertainty_or_duplicate(monkeypatch, package, anonymous, lookup):
    monkeypatch.setattr(ghcr, 'request', lambda url, *a: package if url == ghcr.PACKAGE else (anonymous, {'token': 'anonymous'}))
    monkeypatch.setattr(ghcr, 'manifest', lambda *a: (lookup, {}))
    with pytest.raises(ValueError):
        ghcr.preflight(TAG, 'fake', 'fake')


@pytest.mark.parametrize('metadata', [(404, {}), (403, {}), (200, {**PUBLIC, 'visibility':'private'})])
def test_missing_or_private_package_never_reaches_docker(monkeypatch, metadata):
    monkeypatch.setenv('GITHUB_SHA', SHA)
    monkeypatch.setenv('GH_TOKEN', 'fake')
    monkeypatch.setenv('VERSION', TAG)
    monkeypatch.setattr(ghcr, 'trusted_version', lambda: TAG)
    monkeypatch.setattr(ghcr, 'subprocess', SimpleNamespace(run=pytest.fail, check_output=pytest.fail))
    monkeypatch.setattr(ghcr, 'request', lambda *args: metadata)
    with pytest.raises(ValueError, match='automatic creation is disabled'):
        ghcr.publish()


@pytest.mark.parametrize('anon_status', [200,403])
def test_publish_requires_verified_pull(tmp_path, monkeypatch, anon_status):
    monkeypatch.setattr(ghcr, 'trusted_version', lambda: TAG)
    for key,value in dict(GITHUB_SHA=SHA, GH_TOKEN='fake', VERSION=TAG, SCHEMA='66',
                          RUNNER_TEMP=str(tmp_path), GITHUB_STEP_SUMMARY=str(tmp_path / 'summary')).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(ghcr, 'request', lambda url,*a: (200,PUBLIC) if url==ghcr.PACKAGE else (200,{'token':'anonymous'}))
    results = iter([(404,{}),(200,{'Docker-Content-Digest':DIGEST}),(anon_status,{'Docker-Content-Digest':DIGEST})])
    monkeypatch.setattr(ghcr, 'manifest', lambda *a: next(results))
    calls = []
    def record(args, **kw):
        if args[:2] == ['docker', 'pull']:
            assert kw['env']['DOCKER_CONFIG'] != ghcr.os.environ.get('DOCKER_CONFIG')
        calls.append(args)
        return 'digest: ' + DIGEST
    monkeypatch.setattr(ghcr, 'subprocess', SimpleNamespace(run=record, check_output=record))
    if anon_status != 200:
        with pytest.raises(ValueError):
            ghcr.publish()
        assert not (tmp_path / 'nas-release').exists()
    else:
        ghcr.publish()
        assert ['docker','pull',release.IMAGE+'@'+DIGEST] in calls
        assert (tmp_path / 'nas-release/manifest.json').exists()
    assert calls[-1] == ['docker','logout','ghcr.io']
