"""Inspect the actual local image without starting its application or using the network."""
import argparse
import json
from pathlib import Path
import subprocess

from release import NAS, SOURCE, require, validate_version

CHECK = """
import os, json
from pathlib import Path
from stock_analysis.infrastructure.storage import MIGRATIONS
from stock_analysis.maintenance.nas_upgrade import release_info
info = release_info()
assert info['schema'] == len(info['history'])
assert sorted(p.name for p in Path('stock_analysis/infrastructure/migrations').glob('*.sql')) == sorted(n for _, n in MIGRATIONS)
assert os.geteuid() != 0
assert Path.cwd() == Path('/app')
assert not list(Path('data').iterdir())
paths = list(Path('.').rglob('*'))
assert not any(p.is_symlink() for p in paths)
print(json.dumps([MIGRATIONS[-1][0], sorted(str(p) for p in paths if p.is_file())]))
"""


def expected_paths(root):
    paths = {'.nas-image', 'app.py', 'nas.py', 'control_socket.py', 'requirements-linux.txt',
             'migration.py', 'migration_files.py', 'migration_evidence.py'}
    for base in ('stock_analysis', 'web'):
        for path in (root / base).rglob('*'):
            rel = path.relative_to(root).as_posix()
            if not path.is_file() or rel.startswith('stock_analysis/desktop/'):
                continue
            if path.suffix in ('.py', '.sql', '.css', '.html', '.js', '.json', '.txt', '.LICENSE') or (
                    rel == 'stock_analysis/domains/industries/resources/sws_intermediate.pem'
                    or rel.startswith('web/vendor/notes/LICENSE-')):
                paths.add(rel)
    return sorted(paths)


def audit(image, sha, version):
    validate_version(version, sha)
    meta = json.loads(subprocess.check_output(['docker', 'image', 'inspect', image]))[0]
    require((meta['Os'], meta['Architecture']) == ('linux', 'amd64'), 'wrong platform')
    config = meta['Config']
    require(config['User'] == '65532:65532' and config['Entrypoint'] == ['python', '/app/nas.py']
            and config['Cmd'] == ['serve'], 'unexpected runtime')
    labels = config['Labels']
    for name, value in [('source', SOURCE), ('revision', sha), ('version', version)]:
        require(labels.get('org.opencontainers.image.' + name) == value, 'incorrect OCI ' + name)
    history = subprocess.check_output(['docker', 'history', '--no-trunc', '--format', '{{.CreatedBy}}', image])
    for marker in (b'github_token', b'ghp_', b'github_pat_', b'private key-----', b'copy . ',
                   b'copy data/', b'copy .env', b'copy .git'):
        require(marker not in history.lower(), 'unsafe image history')
    schema, paths = json.loads(subprocess.check_output([
        'docker', 'run', '--pull', 'never', '--rm', '--network', 'none', '--read-only', '--cap-drop', 'ALL',
        '--entrypoint', 'python', image, '-c', CHECK]))
    require(paths == expected_paths(NAS.parents[1]), 'image contents differ from runtime inventory')
    return schema


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('image')
    parser.add_argument('revision')
    parser.add_argument('version')
    args = parser.parse_args()
    print('schema=' + str(audit(args.image, args.revision, args.version)))
