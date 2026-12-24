"""Portable migration paths, file policy and streaming copies."""
import hashlib
import os
from pathlib import PurePosixPath
import re
import stat
import unicodedata


DATABASE = 'stock_analysis.sqlite3'
MANIFEST = 'migration.json'
DATA_DIRS = {
    'company_reports': 'company-report',
    'collection_sources': 'collection-evidence',
    'industry_sources': 'industry-evidence',
    'market_financial_sources': 'financial-evidence',
    'portfolio_sources': 'portfolio-evidence',
    'research_reports': 'research-report',
    'fundamentals': 'local-fundamentals',
    'valuation': 'local-valuation',
    'chips': 'local-chips',
}
MINIMAL_DATA_DIRS = frozenset({'collection_sources', 'company_reports', 'portfolio_sources', 'research_reports'})
OMITTED_DATA_DIRS = (DATA_DIRS.keys() - MINIMAL_DATA_DIRS) | {'verification'}
VERIFICATION_DIRS = {'samples', 'reports', 'audits'}
NOTE_FILES = {'.md', '.markdown', '.txt', '.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp',
              '.svg', '.csv', '.xlsx', '.xls', '.docx', '.mp3', '.m4a', '.wav', '.mp4'}
DATA_FILES = {'.json', '.jsonl', '.csv', '.tsv', '.gz', '.zip', '.pdf', '.html', '.txt',
              '.png', '.jpg', '.jpeg', '.webp', '.gif', '.xls', '.xlsx', '.md'}
_FORBIDDEN = re.compile(r'(^|[._-])(secrets?|credentials?|tokens?|passwords?|dpapi|keyring|cookies?)([._-]|$)', re.I)
_SPECIAL_DIRS = {'ai-private', '__pycache__', 'node_modules', 'logs', 'runtime', 'restore_staging',
                 'venv', 'cache', 'test_cache', 'test-cache'}
_WINDOWS_NAMES = re.compile(r'(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?$', re.I)


def portable(relative):
    parts = relative.split('/')
    if any(not part or part in ('.', '..') or part.endswith((' ', '.'))
           or _WINDOWS_NAMES.fullmatch(part) or re.search(r'[\x00-\x1f\\:<>"|?*]', part)
           for part in parts):
        raise ValueError(f'不可移植或越界的迁移路径：{relative}')
    return parts


def file_kind(name):
    parts = portable(name)
    # The public Legu bootstrap page is archived as an HTTP body. The dataset
    # label refers to anonymous page initialization, not a browser cookie store.
    public_legu = (len(parts) == 5 and parts[:4] == ['data', 'collection_sources', 'legu', 'index.legu.cookie']
                   and (parts[-1].endswith('.zip') or parts[-1].endswith('.raw.gz')))
    if any(part.startswith('.') or part.casefold() in _SPECIAL_DIRS
           or (_FORBIDDEN.search(part) and not (public_legu and index == 3))
           for index, part in enumerate(parts)):
        return None
    suffix = PurePosixPath(name).suffix.casefold()
    if parts == ['data', DATABASE]:
        return 'database'
    if parts[0] == 'notes' and len(parts) >= 2 and suffix in NOTE_FILES:
        return 'note'
    if parts[0] == 'history' and len(parts) >= 2 and suffix == '.sqlite3':
        return 'historical-backup'
    if parts[0] == 'data' and len(parts) >= 3 and suffix in DATA_FILES:
        if len(parts) >= 4 and parts[1] == 'verification' and parts[2] in VERIFICATION_DIRS:
            return 'verification-evidence'
        return DATA_DIRS.get(parts[1])
    return None


def excluded_from_minimal(name):
    """Known data roots intentionally left outside the runtime snapshot."""
    root, _, tail = name.partition('/')
    directory = tail.partition('/')[0]
    return root == 'data' and directory in OMITTED_DATA_DIRS


def minimal_file(name):
    parts = portable(name)
    return parts[0] == 'notes' or name == 'data/' + DATABASE or (
        len(parts) >= 3 and parts[0] == 'data' and parts[1] in MINIMAL_DATA_DIRS)


def collision_check(names):
    normal = {}
    files = set(names)
    for name in sorted(files):
        parts = portable(name)
        for length in range(1, len(parts) + 1):
            path = '/'.join(parts[:length])
            key = unicodedata.normalize('NFC', path).casefold()
            if normal.setdefault(key, path) != path or (length < len(parts) and path in files):
                raise ValueError(f'迁移文件或目录相互冲突：{name}')


def attributes(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise ValueError(f'不能迁移符号链接或目录联接：{path.name}')
    return info


def checked_file(root, name):
    target = root
    parts = portable(name)
    for part in parts[:-1]:
        target = target / part
        if not stat.S_ISDIR(attributes(target).st_mode):
            raise ValueError(f'迁移目录类型无效：{name}')
    target = target / parts[-1]
    info = attributes(target)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f'迁移文件类型无效或存在硬链接：{name}')
    return target, info


def signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def tree_files(root, *, skip=()):
    """Enumerate without following aliases, including unlisted files for verification."""
    if not stat.S_ISDIR(attributes(root).st_mode):
        raise ValueError('迁移目录无效')
    for path in sorted(root.iterdir()):
        if any(path.name.startswith(token) for token in skip):
            continue
        info = attributes(path)
        if stat.S_ISDIR(info.st_mode):
            for relative, file, metadata in tree_files(path, skip=skip):
                yield f'{path.name}/{relative}', file, metadata
        else:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f'迁移文件类型无效：{path.name}')
            yield path.name, path, info


def file_record(path, kind, destination=None, *, expected=None):
    start = attributes(path)
    if expected is not None and signature(start) != expected:
        raise ValueError(f'迁移期间文件发生变化：{path.name}')
    digest = hashlib.sha256()
    length = 0
    with path.open('rb') as source:
        if signature(os.fstat(source.fileno())) != signature(start):
            raise ValueError(f'迁移期间文件被替换：{path.name}')
        if destination is None:
            digest = hashlib.file_digest(source, 'sha256')
            length = start.st_size
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open('xb') as output:
                for chunk in iter(lambda: source.read(1024**2), b''):
                    output.write(chunk)
                    digest.update(chunk)
                    length += len(chunk)
            os.utime(destination, ns=(start.st_atime_ns, start.st_mtime_ns))
    if signature(attributes(path)) != signature(start) or length != start.st_size:
        raise ValueError(f'迁移期间文件发生变化：{path.name}')
    return {'kind': kind, 'size': length, 'sha256': digest.hexdigest()}
