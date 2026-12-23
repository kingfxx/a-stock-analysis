"""Run tests in the actual Linux image. Only test dependencies are downloaded beforehand."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from release import NAS


def run(image):
    with TemporaryDirectory(prefix='nas-tests-') as tmp:
        root = Path(tmp)
        root.chmod(0o755)
        tools = root / 'deploy' / 'nas' / 'tools'
        tools.mkdir(parents=True)
        tests = root / 'tests'
        tests.mkdir()
        for name in ('release.py', 'ghcr.py', 'nas.py'):
            shutil.copyfile(NAS / 'tools' / name, tools / name)
        for name in ('compose.yaml', '.env.example'):
            shutil.copyfile(NAS / name, tools.parent / name)
        for name in ('conftest.py', 'test_nas_runtime.py', 'test_container_control.py', 'test_nas_release.py'):
            shutil.copyfile(NAS.parents[1] / 'tests' / name, tests / name)
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
                        '--only-binary=:all:', '--no-compile', '--target', str(root), 'pytest==8.4.2'], check=True)
        subprocess.run(['docker', 'run', '--pull', 'never', '--rm', '--network', 'none', '--read-only',
                        '--cap-drop', 'ALL', '--tmpfs', '/tmp:rw,mode=1777,size=256m',
                        '--mount', f'type=bind,source={root},target=/checks,readonly',
                        '-e', 'PYTHONPATH=/checks:/checks/deploy/nas/tools',
                        '-e', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD=1',
                        '--entrypoint', 'python', image, '-m', 'pytest', '-p', 'no:cacheprovider',
                        '-q', '--tb=short', '/checks/tests'], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('image')
    run(parser.parse_args().image)
