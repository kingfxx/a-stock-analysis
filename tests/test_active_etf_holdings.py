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
    row, = read(db, ['158900'])['rows']
    assert (row['quantity'], row['value'], row['change']) == (36, 360, 10)
    assert (row['delta'], row['flow'], row['allocation'], row['rate']) == (16, 4, 12, 80)
    assert read(db, ['158900'], '02')['rows'][0]['delta'] is None
    assert read(db, ['158900','158901'])['rows'][0]['delta'] is None
    conn.execute("UPDATE etf_pcf_components SET quantity=0,substitution_flag='2' WHERE snapshot_id=1")
    assert read(db, ['158900'])['rows'][0]['delta'] is None
    conn.close()
