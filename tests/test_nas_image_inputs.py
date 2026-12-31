"""Host-side Git integration checks for the NAS image build inputs."""
from deploy.nas.tools import release


def test_image_change_uses_docker_context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git = release.subprocess.check_output
    git(['git', 'init', '-q'])
    git(['git', 'config', 'user.name', 'NAS test'])
    git(['git', 'config', 'user.email', 'nas-test@example.invalid'])
    git(['git', 'commit', '-q', '--allow-empty', '-m', 'baseline'])
    baseline = git(['git', 'rev-parse', 'HEAD'], text=True).strip()
    for path, expected in (
        ('tests/test_nas_release.py', False),
        ('.gitignore', False),
        ('deploy/nas/README.md', False),
        ('deploy/nas/tools/ghcr.py', False),
        ('stock_analysis/desktop/__init__.py', False),
        ('stock_analysis/domains/example/data/scratch.py', False),
        ('web/README.md', False),
        ('app.py', True),
        ('stock_analysis/runtime.py', True),
        ('stock_analysis/infrastructure/migrations/999_example.sql', True),
        ('web/features/market/chart.js', True),
        ('web/asset-map.json', True),
        ('deploy/nas/tools/control_socket.py', True),
        ('deploy/nas/image/requirements-linux.txt', True),
        (release.DOCKERFILE, True),
        (release.CONTEXT_RULES, True),
    ):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('change')
        git(['git', 'add', '--', path])
        tree = git(['git', 'write-tree'], text=True).strip()
        assert release.image_changed(baseline, tree) is expected, path
        assert release.image_changed(tree, baseline) is expected, path
        git(['git', 'reset', '-q', 'HEAD', '--', path])
