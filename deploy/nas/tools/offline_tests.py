"""Run tests in the actual Linux image with outbound networking disabled."""
import argparse
from importlib.util import find_spec
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from release import NAS


def run(image, *, p6=False):
    with TemporaryDirectory(prefix='nas-tests-') as tmp:
        root = Path(tmp)
        root.chmod(0o755)
        tools = root / 'deploy' / 'nas' / 'tools'
        tools.mkdir(parents=True)
        tests = root / 'tests'
        tests.mkdir()
        for name in ('release.py', 'ghcr.py', 'nas.py', 'release_state.py', 'maintenance_docker.py',
                     'compose_update.py', 'synology.py', 'synology_docker.py', 'xueqiu_init.py', 'smoke.py'):
            shutil.copyfile(NAS / 'tools' / name, tools / name)
        (tools.parent / 'test').mkdir()
        for name in ('test/compose.yaml', 'test/.env.example'):
            shutil.copyfile(NAS / name, tools.parent / name)
        source_tests = NAS.parents[1] / 'tests'
        names = ['conftest.py', 'test_nas_runtime.py', 'test_nas_auth.py', 'nas_pdf_fixture.py']
        if p6:
            names += ['test_collection_provider_pacing.py', 'test_shipping_ocr.py', 'test_nas_p6.py']
            fixtures = tests / 'fixtures' / 'shipping'
            fixtures.mkdir(parents=True)
            for name in ('2026-08.png', '2026-09.png', '2026-08-rows.json'):
                shutil.copyfile(source_tests / 'fixtures' / 'shipping' / name, fixtures / name)
            for package in ('pytest', '_pytest', 'iniconfig', 'packaging', 'pluggy', 'pygments', 'py'):
                spec = find_spec(package)
                if not spec or not spec.origin:
                    raise RuntimeError(f'P6 离线验收需要宿主机已安装 {package}')
                if spec.submodule_search_locations:
                    shutil.copytree(next(iter(spec.submodule_search_locations)), root / package,
                                    ignore=shutil.ignore_patterns('__pycache__'))
                else:
                    shutil.copyfile(spec.origin, root / Path(spec.origin).name)
        else:
            names += ['test_container_control.py', 'test_nas_release.py', 'test_nas_upgrade.py']
            subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
                            '--only-binary=:all:', '--no-compile', '--target', str(root), 'pytest==8.4.2'], check=True)
        for name in names:
            shutil.copyfile(source_tests / name, tests / name)
        subprocess.run(['docker', 'run', '--pull', 'never', '--rm', '--network', 'none', '--read-only',
                        '--cap-drop', 'ALL', '--tmpfs', '/tmp:rw,mode=1777,size=256m',
                        '--mount', f'type=bind,source={root},target=/checks,readonly',
                        '-e', 'PYTHONPATH=/checks:/checks/tests:/checks/deploy/nas/tools',
                        '-e', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD=1',
                        '--entrypoint', 'python', image, '-m', 'pytest', '-p', 'no:cacheprovider',
                        '-q', '--tb=short', '/checks/tests'], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('image')
    parser.add_argument('--p6', action='store_true', help='P6 tests using only already-installed host test libraries')
    args = parser.parse_args()
    run(args.image, p6=args.p6)
