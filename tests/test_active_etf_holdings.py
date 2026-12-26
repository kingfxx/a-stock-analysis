import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from stock_analysis.domains.etfs.holdings_reader import read, trend


def test_adjacent_baskets_and_revisions():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    db = SimpleNamespace(connection=lambda: nullcontext(conn))
    migration = Path(__file__).parents[1] / 'stock_analysis/infrastructure/migrations/066_etf_daily.sql'
    conn.executescript(migration.read_text(encoding='utf8'))
    conn.executescript("""
        CREATE TABLE sw_imports(id,member_import_id);
        CREATE TABLE sw_memberships(import_id,stock_code,effective_date,industry_code);
        CREATE TABLE sw_membership_history(import_id,stock_code,effective_date,industry_code);
        CREATE TABLE sw_industries(code,name,parent_code);
        INSERT INTO sw_imports VALUES (1,1);
        INSERT INTO sw_industries VALUES ('1','食品',NULL),('2','白酒','1'),('3','酿酒','2');
        INSERT INTO sw_membership_history VALUES (1,'600519','01','3');
        INSERT INTO sw_memberships VALUES (1,'600519','06','4');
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
    def series(days):
        points = trend(db, ['158900'], '05', '600519', days)['points']
        return [point['quantity'] for point in points]

    assert series(30) == [None, 20, 36]
    assert series(1) == [36]
    assert trend(db, ['158900'], '05', '600519', 1)['points'][0]['change'] == 16
    conn.execute("UPDATE etf_pcf_components SET substitution_flag='2' WHERE snapshot_id=3")
    assert series(60) == [None, 20, None]
    conn.execute("UPDATE etf_pcf_components SET substitution_flag='1' WHERE snapshot_id=3")
    latest = read(db, ['158900'])
    assert latest['price_day']=='05' and latest['rows'][0]['value']==396
    assert latest['rows'][0]['industry_path']==('食品','白酒','酿酒')
    assert read(db, ['158900'], '02')['price_day']=='02'
    result = read(db, ['158900'], pricing='prior')
    assert result['funds']['158900']['assets'] == 150
    assert result['funds']['158900']['name'] == '南方均衡配置'
    row, = result['rows']
    assert row['price'] == 10
    assert (row['quantity'], row['value'], row['change']) == (36, 360, 10)
    assert (row['delta'], row['flow'], row['allocation'], row['rate']) == (16, 4, 12, 80)
    assert read(db, ['158900'], '02')['rows'][0]['delta'] is None
    assert read(db, ['158900'], days=10)['paired'] == 0
    with conn:
        conn.execute("SAVEPOINT window")
        for days in (10, 30):
            conn.executemany("INSERT INTO market_trading_calendar VALUES (?)",
                             [(f'03.{i:02}',) for i in range(1 if days == 10 else 10, days)])
            conn.execute("UPDATE etf_pcf_snapshots SET previous_date=? WHERE trade_date='05'",
                         (f'03.{days-1:02}',))
            conn.execute("UPDATE etf_daily_shares SET trade_date=? WHERE trade_date!='01'",
                         (f'03.{days-1:02}',))
            conn.execute("UPDATE etf_pcf_components SET quantity=1 WHERE snapshot_id=3")
            window = read(db, ['158900'], days=days)
            assert trend(db, ['158900'], '05', '600519', days)['points'][-1]['change'] is None
            assert window['baseline'] == '02' and window['rows'][0]['delta'] == -14
            assert read(db, ['158900'])['paired'] == 0
        conn.execute("ROLLBACK TO window")
    partial = read(db, ['158900','158901'])
    assert partial['paired'] == 1 and partial['rows'][0]['delta'] == 16
    conn.execute("UPDATE etf_pcf_components SET quantity=0,substitution_flag='2' WHERE snapshot_id=1")
    assert read(db, ['158900'])['rows'][0]['delta'] is None
    first = read(db, ['158900'], '02')['funds']['158900']
    assert first['unknown'] == [dict(code='600519', name='茅台', industry='白酒', industry_path=('食品','白酒','酿酒'))]
    assert first['assets'] is None
    conn.execute("DELETE FROM market_trade_snapshot WHERE trade_date='05'")
    conn.execute("INSERT INTO market_trading_calendar VALUES ('04')")
    conn.execute("UPDATE etf_pcf_snapshots SET previous_date='04' WHERE trade_date='05'")
    assert series(90)[-1] is None
    conn.execute("UPDATE etf_daily_shares SET trade_date='04' WHERE trade_date='02'")
    assert series(90) == [None, None, None, 36]
    weekly = read(db, ['158900'])
    assert weekly['price_day']=='02' and weekly['lag']==2
    assert weekly['rows'][0]['change'] is None and weekly['rows'][0]['price']==10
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
