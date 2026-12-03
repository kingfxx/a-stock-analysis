"""Read and publish the current verified mainland trading calendar."""

from datetime import date, datetime
from pathlib import Path

from stock_analysis.collection.collection import digest, encoded, read_source
from stock_analysis.infrastructure.storage import utc_now


MIN_DAYS = 1000
PARSER_VERSION = 'sina-calendar-v1'


def decode_sina_calendar(text):
    from .sina_trading_calendar_parser import parse_calendar

    script = (Path(__file__).parent / 'resources' / 'sina_trade_calendar.js').read_text(encoding='utf-8')
    return parse_calendar(text, script)


def _current(conn):
    state = conn.execute('SELECT * FROM market_trading_calendar_state WHERE id=1').fetchone()
    days = {row[0] for row in conn.execute('SELECT trade_date FROM market_trading_calendar')}
    if state and (len(days) != state['date_count'] or _date_hash(days) != state['dates_sha256']):
        raise ValueError('已保存的交易日历校验失败')
    return (days, state['source_id']) if state else (set(), None)


def _date_hash(days):
    return digest('\n'.join(sorted(days)).encode('ascii'))


def _source_order(row):
    return datetime.fromisoformat(row['obtained_at']), row['id']


def publish_calendar(db, days, source_id, *, batch_id=None, required_day=None):
    if len(days) < MIN_DAYS or any(date.fromisoformat(day).isoformat() != day for day in days):
        raise ValueError('交易日历响应不完整或日期无效')
    first_day, last_day = min(days), max(days)
    if required_day and not first_day <= required_day <= last_day:
        raise ValueError('交易日历未覆盖本轮运行日期')
    dates_hash = _date_hash(days)
    with db.connection(write=True) as conn:
        source = conn.execute("SELECT * FROM collection_sources WHERE id=? AND dataset='index.calendar' "
                              "AND source_system='sina' AND file_path IS NOT NULL", (source_id,)).fetchone()
        if source is None or (batch_id is None and source['parse_status'] != 'complete') or (
                batch_id is not None and source['batch_id'] != batch_id):
            raise ValueError('交易日历缺少对应来源证据')
        state = conn.execute('SELECT * FROM market_trading_calendar_state WHERE id=1').fetchone()
        now = utc_now()
        newer = True
        if state:
            checked = conn.execute('SELECT id,obtained_at FROM collection_sources WHERE id=?',
                                   (state['checked_source_id'],)).fetchone()
            newer = _source_order(source) > _source_order(checked)
            if not newer:
                published_days, published_source = _current(conn)
                if required_day and not min(published_days) <= required_day <= max(published_days):
                    raise ValueError('较新的已发布日历未覆盖本轮运行日期')
            elif first_day > state['first_day'] or last_day < state['last_day']:
                raise ValueError('交易日历覆盖范围回缩')
            else:
                published_days, published_source = days, source_id
        else:
            published_days, published_source = days, source_id
        if newer:
            if state and state['dates_sha256'] == dates_hash:
                conn.execute('UPDATE market_trading_calendar_state SET checked_source_id=?,checked_at=? WHERE id=1',
                             (source_id, now))
                published_source = state['source_id']
            else:
                previous = {row[0] for row in conn.execute('SELECT trade_date FROM market_trading_calendar')}
                conn.executemany('DELETE FROM market_trading_calendar WHERE trade_date=?',
                                 [(day,) for day in previous - days])
                conn.executemany('INSERT INTO market_trading_calendar VALUES (?)',
                                 [(day,) for day in sorted(days - previous)])
                conn.execute('''INSERT INTO market_trading_calendar_state VALUES (1,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET date_count=excluded.date_count,first_day=excluded.first_day,
                    last_day=excluded.last_day,dates_sha256=excluded.dates_sha256,parser_version=excluded.parser_version,
                    source_id=excluded.source_id,checked_source_id=excluded.checked_source_id,
                    published_at=excluded.published_at,checked_at=excluded.checked_at''',
                    (len(days), first_day, last_day, dates_hash, PARSER_VERSION, source_id, source_id, now, now))
        if batch_id is not None:
            conn.execute("UPDATE collection_sources SET parse_status='complete',fields_json=? WHERE id=?",
                         (encoded(['trading_date']), source_id))
            conn.execute("UPDATE collection_batches SET status='complete',coverage_status='unknown',"
                         'finished_at=?,result_json=? WHERE id=?',
                         (now, encoded(dict(count=len(days),source_id=source_id,
                                            calendar_source_id=published_source)), batch_id))
        return published_days, published_source


def prepare_calendar(db, *, decode=decode_sina_calendar, progress=None):
    """Read published dates or initialize once from the existing verified archive."""
    with db.connection() as conn:
        days, source_id = _current(conn)
        if source_id is not None:
            return days, source_id
        row = conn.execute("SELECT id FROM collection_sources WHERE dataset='index.calendar' "
                           "AND source_system='sina' AND parse_status='complete' AND file_path IS NOT NULL "
                           'ORDER BY obtained_at DESC,id DESC LIMIT 1').fetchone()
    if row is None:
        return set(), None
    try:
        raw, _ = read_source(db, row[0])
    except FileNotFoundError:
        if progress:
            progress(f'交易日历来源 #{row[0]} 的历史归档缺失')
        return set(), None
    days = decode(raw.decode('utf-8-sig'))
    if len(days) < MIN_DAYS:
        return set(), None
    return publish_calendar(db, days, row[0])
