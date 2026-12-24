"""Validate database references and portable evidence without modifying facts."""
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import PureWindowsPath
import re
from zipfile import ZipFile

from stock_analysis.domains.research.reports.company_report_service import CompanyReportService

if __package__:
    from .migration_files import excluded_from_minimal, portable
else:
    from migration_files import excluded_from_minimal, portable


def data_path(value):
    """Resolve a registered data-relative or former project-root path."""
    parts = PureWindowsPath(value).parts
    indices = [index for index, part in enumerate(parts) if part.casefold() == 'data']
    candidate = '/'.join(parts[indices[-1] + 1:] if indices else parts)
    portable(candidate)
    return 'data/' + candidate


def market_financial_path(value):
    """Older market financial rows store paths relative to their own source root."""
    path = data_path(value)
    first, separator, _ = path.removeprefix('data/').partition('/')
    if separator and re.fullmatch(r'\d{4}-\d{2}-\d{2}', first):
        return 'data/market_financial_sources/' + path.removeprefix('data/')
    return path


def _read_hash(stream, expected_bytes=None):
    digest = hashlib.sha256()
    length = 0
    for chunk in iter(lambda: stream.read(1024**2), b''):
        length += len(chunk)
        if expected_bytes is not None and length > expected_bytes:
            raise ValueError('来源字节数超出登记值')
        digest.update(chunk)
    if expected_bytes is not None and length != expected_bytes:
        raise ValueError('来源字节数不符')
    return digest.hexdigest()


def _verify_payload(stream, record):
    if _read_hash(stream, record['stored_bytes']) != record['stored_sha256']:
        raise ValueError('来源存储哈希不符')
    stream.seek(0)
    with gzip.GzipFile(fileobj=stream) as raw:
        if _read_hash(raw, record.get('raw_bytes')) != record['raw_sha256']:
            raise ValueError('来源原文哈希不符')


def _collection_evidence(db, files, sources, mappings):
    original = {}
    metadata = 0
    for row in sources:
        path = row['file_path']
        if path is None:
            if any(row[field] is not None for field in
                   ('stored_bytes', 'raw_bytes', 'stored_sha256', 'raw_sha256', 'compression')):
                raise ValueError('无正文的来源记录包含正文元数据')
            metadata += 1
            continue
        if (not path.startswith('collection_sources/') or row['compression'] != 'gzip'
                or not isinstance(row['raw_bytes'], int)):
            raise ValueError('来源文件位置或格式无效')
        portable(path)
        keys = ('raw_sha256', 'stored_sha256', 'raw_bytes', 'stored_bytes')
        identity = {key: row[key] for key in keys}
        if original.setdefault(path, identity) != identity:
            raise ValueError('同一路径的来源证据冲突')
    archived = set()
    zip_paths = [name for name in files if name.startswith('data/collection_sources/') and name.endswith('.zip')]
    used_mappings = set()
    for name in sorted(zip_paths):
        local = name.removeprefix('data/')
        with ZipFile(db.path.parent / local) as archive:
            members = archive.namelist()
            manifest = json.loads(archive.read('archive-manifest.json'))
            if manifest['version'] != 1 or not isinstance(manifest['members'], list):
                raise ValueError('来源 ZIP 清单版本无效')
            recorded = [record['name'] for record in manifest['members']]
            if len(members) != len(set(members)) or sorted(members) != sorted(['archive-manifest.json', *recorded]):
                raise ValueError('来源 ZIP 存在缺失、额外或重复的成员')
            for item in manifest['members']:
                path, member = item['path'], item['name']
                if len(portable(member)) != 1 or path != local.rsplit('/', 1)[0] + '/' + member:
                    raise ValueError('来源 ZIP 成员与原路径不匹配')
                mapping = mappings.get(path)
                registered = original.get(path)
                if mapping:
                    expected = (local, member, item['stored_sha256'], item['stored_bytes'], files[name]['sha256'], 1)
                    fields = ('archive_path', 'member_path', 'stored_sha256', 'stored_bytes',
                              'archive_sha256', 'archive_version')
                    if tuple(mapping[field] for field in fields) != expected or path in used_mappings:
                        raise ValueError('来源 ZIP 与数据库登记不一致')
                    used_mappings.add(path)
                if registered and any(item[field] != registered[field] for field in
                                      ('stored_sha256', 'stored_bytes', 'raw_sha256')):
                    raise ValueError('来源 ZIP 与来源记录哈希不一致')
                with archive.open(member) as stream:
                    _verify_payload(stream, registered or item)
                if path in archived:
                    raise ValueError('来源原路径存在多个 ZIP 成员')
                archived.add(path)
    if set(mappings) != used_mappings:
        raise ValueError('已登记来源 ZIP 缺失')
    for path, record in original.items():
        if 'data/' + path in files:
            with (db.path.parent / path).open('rb') as stream:
                _verify_payload(stream, record)
        elif path not in archived:
            raise ValueError(f'来源原件或归档缺失：{path}')
    return {'physical_sources': len(original), 'requests_without_body': metadata, 'source_archives': len(zip_paths)}


def _legacy(rows, files, *, minimal=False):
    by_hash = defaultdict(list)
    for name, entry in files.items():
        if entry['kind'] not in ('database', 'historical-backup', 'note'):
            by_hash[entry['sha256']].append(name)
    result = []
    for (table, value), digest in sorted(rows.items()):
        try:
            candidate = data_path(value)
        except ValueError:
            candidate = None
        if candidate in files and (not digest or files[candidate]['sha256'] == digest):
            result.append({'table': table, 'original': value, 'file': candidate,
                           'matched_by': 'path-and-hash' if digest else 'path'})
        else:
            options = by_hash.get(digest, [])
            matched_by = 'hash' if len(options) == 1 else 'unresolved'
            if matched_by == 'unresolved' and minimal and candidate and excluded_from_minimal(candidate):
                matched_by = 'excluded'
            result.append({'table': table, 'original': value, 'file': options[0] if len(options) == 1 else None,
                           'matched_by': matched_by})
    return result


def verify_evidence(db, files, *, minimal=False):
    report = db.check()
    if report['journal_mode'] != 'delete':
        raise ValueError('迁移快照必须是独立的 DELETE 模式 SQLite 文件')
    with db.connection() as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {name: conn.execute('SELECT count(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
                  for name in tables}
        sources = [dict(row) for row in conn.execute('SELECT * FROM collection_sources')]
        mappings = {row['file_path']: row for row in conn.execute('SELECT * FROM collection_source_archive_members')}
        docs = conn.execute('SELECT relative_path,content_hash FROM company_report_documents ORDER BY id').fetchall()
        parses = conn.execute("SELECT relative_path FROM company_report_parses WHERE status='succeeded'").fetchall()
        market = conn.execute('SELECT file_path, content_hash, raw_bytes, stored_bytes FROM market_financial_sources').fetchall()
        prices = conn.execute('SELECT file_path, content_hash FROM market_price_sources').fetchall()
        portfolio = {row[0] for row in conn.execute(
            'SELECT source_sha256 FROM portfolio_snapshots UNION SELECT source_sha256 FROM portfolio_ledger_entries')}
        imports = conn.execute('SELECT path,content_hash FROM legacy_imports ORDER BY path,dataset').fetchall()
        historical = {('legacy_imports', path): digest for path, digest in imports}
        import_hashes = dict(imports)
        for (path,) in conn.execute('SELECT DISTINCT source_path FROM legacy_valuation_snapshots'):
            historical['legacy_valuation_snapshots', path] = import_hashes.get(path)
        for (path,) in conn.execute('SELECT DISTINCT source_path FROM report_overrides WHERE source_path IS NOT NULL'):
            if ('/' in path or '\\' in path) and not re.match(r'^https?://', path, re.IGNORECASE):
                historical['report_overrides', path] = None
        for field, path in embedded_references(conn):
            historical[field, path] = import_hashes.get(path)
    service = CompanyReportService(db)
    for path, digest in docs:
        relative = 'data/company_reports/' + service._relative(service.resolve(path))
        if files.get(relative, {}).get('sha256') != digest:
            raise ValueError(f'正式财报原件缺失或哈希不符：{path}')
    for (path,) in parses:
        relative = 'data/company_reports/' + service._relative(service.resolve(path))
        if relative not in files:
            raise ValueError(f'正式财报解析文件缺失：{path}')
    excluded = set()
    for path, digest in prices:
        name = data_path(path)
        if minimal and excluded_from_minimal(name):
            excluded.add(('market_price_sources', path))
            continue
        if files.get(name, {}).get('sha256') != digest:
            raise ValueError(f'季度价格来源缺失或哈希不符：{path}')
    for path, digest, raw_size, stored_size in market:
        name = market_financial_path(path)
        if minimal and excluded_from_minimal(name):
            excluded.add(('market_financial_sources', path))
            continue
        if files.get(name, {}).get('size') != stored_size:
            raise ValueError(f'市场财务来源缺失或大小不符：{path}')
        target = db.path.parent / name.removeprefix('data/')
        opener = gzip.open if target.suffix == '.gz' else open
        with opener(target, 'rb') as stream:
            if _read_hash(stream, raw_size) != digest:
                raise ValueError(f'市场财务来源原文哈希不符：{path}')
    archived_portfolio = {item['sha256'] for name, item in files.items()
                          if name.startswith('data/portfolio_sources/')
                          and name.rsplit('/', 1)[-1].split('.', 1)[0] == item['sha256']}
    if not portfolio <= archived_portfolio:
        raise ValueError('持仓或交易的原始文件缺失或哈希不符')
    collection = _collection_evidence(db, files, sources, mappings)
    legacy = _legacy(historical, files, minimal=minimal)
    legacy.extend({'table': table, 'original': path, 'file': None, 'matched_by': 'excluded'}
                  for table, path in sorted(excluded))
    return {'schema': report['schema_version'], 'journal_mode': report['journal_mode'],
            'tables': counts, **collection}, legacy


def _embedded_paths(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _embedded_paths(item)
    elif isinstance(value, list):
        for item in value:
            yield from _embedded_paths(item)
    elif isinstance(value, str) and re.match(
            r'^(?:[A-Za-z]:[\\/]|/|(?:data|verification|industry_sources|company_reports)[\\/])', value):
        yield value


def embedded_references(connection):
    for table, column in (('legacy_valuation_snapshots', 'row_json'), ('ai_analysis_snapshots', 'source_manifest_json'),
                          ('sw_imports', 'source_manifest_json'), ('sw_financial_provenance', 'provenance_json'),
                          ('sw_cap_provenance', 'provenance_json')):
        for (value,) in connection.execute(f'SELECT DISTINCT {column} FROM {table}'):
            for path in _embedded_paths(json.loads(value)):
                yield table + '.' + column, path
