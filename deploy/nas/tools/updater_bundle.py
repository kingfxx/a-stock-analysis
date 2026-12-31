"""Package only the DSM host tools, with normalized line endings."""
import hashlib
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

FILES = ('update.sh', 'UPDATE.md', 'compose.synology.yaml', 'tools/release.py',
         'tools/release_state.py', 'tools/maintenance_docker.py',
         'tools/compose_update.py', 'tools/synology.py', 'tools/synology_docker.py', 'tools/xueqiu_init.py',
         'compose.xueqiu.yaml', 'compose.xueqiu-compat.yaml', 'test/xueqiu-seccomp.json')
SYNOLOGY_TEMPLATES = {'compose.synology.yaml', 'compose.xueqiu.yaml', 'compose.xueqiu-compat.yaml'}


def build(destination):
    root = Path(__file__).resolve().parents[1]
    with ZipFile(destination, 'x', compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            source = root / 'synology' / name if name in SYNOLOGY_TEMPLATES else root / name
            archive.writestr(name, source.read_text(encoding='utf8'))
    print('DSM updater SHA256', hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__ == '__main__':
    build(Path(sys.argv[1]))
