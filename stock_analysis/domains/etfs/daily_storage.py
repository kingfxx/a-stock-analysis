"""Atomic publication of validated basket and share revisions."""
from stock_analysis.collection.collection import digest, encoded
from stock_analysis.infrastructure.storage import utc_now


def save_pcf(conn, batch, sid, code, day, parsed):
    header, rows = parsed
    exchange = 'sh' if code.startswith('5') else 'sz'
    source = exchange + '_pcf'
    key = exchange, code, day, source
    previous = conn.execute("""SELECT * FROM etf_pcf_snapshots WHERE exchange=? AND code=?
        AND trade_date=? AND source=? AND definition_version='pcf-v1' ORDER BY revision DESC LIMIT 1""", key).fetchone()
    checksum = digest(encoded(parsed).encode())
    if previous and previous['content_hash'] == checksum:
        return 0
    if previous:
        for field, value in zip(('nav','unit_nav','cash_difference','estimated_cash'), header[2:6]):
            if previous[field] is not None and value is None:
                raise ValueError(f'清单 {field} 由有值变空，需核对')
    snapshot = conn.execute("""INSERT INTO etf_pcf_snapshots
        (exchange,code,trade_date,source,previous_date,creation_unit,nav,unit_nav,cash_difference,
         estimated_cash,component_count,revision,definition_version,content_hash,updated_at,source_id,batch_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pcf-v1',?,?,?,?)""",
        (*key,*header,previous['revision']+1 if previous else 1,checksum,utc_now(),sid,batch)).lastrowid
    conn.executemany('INSERT INTO etf_pcf_components VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                     ((snapshot,n,*row) for n,row in enumerate(rows,1)))
    return len(rows)


def save_shares(conn, batch, sid, exchange, day, values, source):
    current = {r['code']:r for r in conn.execute("""SELECT code,revision,total_shares FROM etf_daily_shares
        WHERE exchange=? AND trade_date=? AND source=? ORDER BY revision""",(exchange,day,source))}
    if source != 'sz_history' and current.keys() - values.keys():
        raise ValueError('同日份额复查缺少已发布基金')
    unit, precision = ('份',1) if source=='sz_list' else ('万份',100)
    stamp = utc_now()
    records = []
    for code,value in values.items():
        old = current.get(code)
        if not old or old['total_shares'] != value:
            records.append((exchange,code,day,source,old['revision']+1 if old else 1,
                            value,unit,precision,stamp,sid,batch))
    conn.executemany('INSERT INTO etf_daily_shares VALUES(?,?,?,?,?,?,?,?,?,?,?)', records)
    return len(records)

