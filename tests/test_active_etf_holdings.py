import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from stock_analysis.domains.etfs.holdings_reader import read


def test_adjacent_baskets_and_revisions():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    db = SimpleNamespace(connection=lambda: nullcontext(conn))
    migration = Path(__file__).parents[1] / 'stock_analysis/infrastructure/migrations/066_etf_daily.sql'
    conn.executescript(migration.read_text(encoding='utf8'))
    conn.executescript("""
        CREATE TABLE market_trading_calendar(trade_date);
        INSERT INTO market_trading_calendar VALUES ('01'),('02'),('05');
        CREATE TABLE market_trade_snapshot(exchange,security_code,trade_date,close_price,change_rate,board_name,is_latest);
        INSERT INTO market_trade_snapshot VALUES ('sh','600519','02',10,5,'酒',1),('sh','600519','05',11,10,'酒',1);
        INSERT INTO etf_daily_shares VALUES
          ('sz','158900','01','sz_list',1,100,'',1,'',1,1),
          ('sz','158900','02','sz_list',1,110,'',1,'',1,1),
          ('sz','158900','02','sz_list',2,120,'',1,'',1,1),
          ('sz','158900','02','sz_history',3,150,'',1,'',1,1);
    """)
    for idx, day, ref, unit, rev, qty in [(1,'02','01',10,1,2),(2,'05','02',20,1,4),(3,'05','02',20,2,6)]:
        conn.execute("""INSERT INTO etf_pcf_snapshots VALUES
            (?,'sz','158900',?,?,?,NULL,NULL,NULL,NULL,1,'sz_pcf',?,'pcf-v1','','',1,1)""",
                     (idx, day, ref, unit, rev))
        conn.execute("""INSERT INTO etf_pcf_components VALUES
            (?,1,'101','600519','茅台',0,?,'1',NULL,NULL,NULL,NULL)""", (idx, qty))
    conn.execute("UPDATE etf_pcf_snapshots SET nav='1.25' WHERE id=3")
    result = read(db, ['158900'])
    assert result['funds']['158900']['assets'] == 150
    assert result['funds']['158900']['name'] == '南方均衡配置'
    row, = result['rows']
    assert row['price'] == 10
    assert (row['quantity'], row['value'], row['change']) == (36, 360, 10)
    assert (row['delta'], row['flow'], row['allocation'], row['rate']) == (16, 4, 12, 80)
    assert read(db, ['158900'], '02')['rows'][0]['delta'] is None
    partial = read(db, ['158900','158901'])
    assert partial['paired'] == 1 and partial['rows'][0]['delta'] == 16
    conn.execute("UPDATE etf_pcf_components SET quantity=0,substitution_flag='2' WHERE snapshot_id=1")
    assert read(db, ['158900'])['rows'][0]['delta'] is None
    first = read(db, ['158900'], '02')['funds']['158900']
    assert first['unknown'] == [dict(code='600519', name='茅台')]
    assert first['assets'] is None
    conn.close()


def test_only_positive_pairs_contribute_to_change():
    from stock_analysis.domains.etfs.holdings import rankings

    key = ('sh', '600519')
    quotes = {key: (10, None, None, '茅台')}

    def snapshot(**values):
        return ({f: (100, [(key, q)]) for f, q in values.items()}, dict.fromkeys(values, 100))

    old = snapshot(a=20, b=30, c=None, d=40, e=90)
    today = snapshot(a=35, b=25, c=70, d=None, f=80)
    row, = rankings(today, old, quotes)
    assert row['quantity'] == 210
    assert row['changes'] == {'a': 15, 'b': -5}
    assert row['transitions'] == {'c': '清单转正', 'd': '清单转零'}
    assert (row['delta'], row['rate'], row['flow'], row['allocation']) == (10, 20, 0, 10)
    flat, = rankings(snapshot(a=25, b=25), old, quotes)
    assert flat['delta'] == flat['rate'] == 0
    missing, = rankings(snapshot(c=30, f=10), old, quotes)
    assert missing['delta'] is None and missing['rate'] is None
