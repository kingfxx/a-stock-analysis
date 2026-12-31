import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from stock_analysis.domains.etfs.holdings_reader import read, trend


@pytest.fixture
def holdings_db():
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
        CREATE TABLE market_trade_snapshot(id INTEGER PRIMARY KEY, exchange,security_code,trade_date,
            close_price,change_rate,board_name,is_latest,updated_at);
        INSERT INTO market_trade_snapshot(exchange,security_code,trade_date,close_price,change_rate,board_name,is_latest)
          VALUES ('sh','600519','02',10,5,'酒',1),('sh','600519','05',11,10,'酒',1);
        CREATE TABLE instruments(id INTEGER PRIMARY KEY, exchange, code);
        CREATE TABLE raw_daily_prices(instrument_id,source,trade_date,close);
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
    yield conn, db
    conn.close()


def test_adjacent_baskets_and_revisions(holdings_db):
    conn, db = holdings_db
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
    partial_calendar = read(db, ['158900'], days=10)
    assert partial_calendar['baseline'] is None
    assert partial_calendar['paired'] == 1 and partial_calendar['rows'][0]['delta'] == 16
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


def test_window_uses_each_funds_available_dates(holdings_db):
    conn, db = holdings_db
    conn.execute("INSERT INTO market_trading_calendar VALUES ('00'),('03'),('04')")
    conn.execute("UPDATE etf_pcf_snapshots SET previous_date='04' WHERE trade_date='05'")
    conn.execute("UPDATE etf_daily_shares SET trade_date='04' WHERE trade_date='02'")
    conn.executescript("""
        INSERT INTO etf_daily_shares VALUES
          ('sz','158901','01','sz_list',1,100,'',1,'',1,1),
          ('sz','158901','02','sz_list',1,200,'',1,'',1,1),
          ('sz','158902','03','sz_list',1,100,'',1,'',1,1);
        INSERT INTO etf_pcf_snapshots VALUES
          (4,'sz','158901','02','01',10,NULL,NULL,NULL,NULL,1,'sz_pcf',1,'pcf-v1','','',1,1),
          (5,'sz','158901','03','02',10,NULL,NULL,NULL,NULL,1,'sz_pcf',1,'pcf-v1','','',1,1),
          (6,'sz','158902','04','03',10,NULL,NULL,NULL,NULL,1,'sz_pcf',1,'pcf-v1','','',1,1);
        INSERT INTO etf_pcf_components VALUES
          (4,1,'101','600000','浦发银行',0,6,'1',NULL,NULL,NULL,NULL),
          (5,1,'101','600000','浦发银行',0,2,'1',NULL,NULL,NULL,NULL),
          (6,1,'101','600000','浦发银行',0,7,'1',NULL,NULL,NULL,NULL);
    """)
    codes = ['158900', '158901', '158902']
    result = read(db, codes, days=5)
    assert result['baseline'] == '00' and result['paired'] == 2
    assert {f: (r['start'], r['end']) for f, r in result['comparison'].items()} == {
        '158900': ('02', '05'), '158901': ('02', '03'),
    }
    rows = {r['code']: r for r in result['rows']}
    assert rows['600519']['quantity'] == 36 and rows['600519']['delta'] == 16
    history = rows['600000']
    assert history['quantity'] is None and history['value'] is None and history['funds'] == []
    assert history['change_value'] is None
    assert (history['delta'], history['flow'], history['allocation']) == (-20, 60, -80)
    assert read(db, codes, days=1)['paired'] == 0
    assert read(db, codes, days=2)['paired'] == 0


def test_change_market_value_uses_latest_unadjusted_close(holdings_db):
    conn, db = holdings_db
    conn.executescript("""
        INSERT INTO instruments VALUES (1,'sh','600519');
        INSERT INTO raw_daily_prices VALUES (1,'tencent','05',12),(1,'tencent','06',13);
        INSERT INTO market_trade_snapshot(exchange,security_code,trade_date,close_price,is_latest,updated_at)
          VALUES ('sh','600519','06',14,1,'06'),('sh','600519','08',90,0,'08'),('sh','600519','09',0,1,'09');
    """)
    row, = read(db, ['158900'], pricing='prior')['rows']
    assert row['price'] == 10 and row['value'] == 360
    assert (row['change_price'], row['change_price_day'], row['change_value']) == (13, '06', 208)

    conn.executescript("""
        INSERT INTO market_trade_snapshot(exchange,security_code,trade_date,close_price,is_latest,updated_at)
          VALUES ('sh','600519','07',15,1,'07');
        UPDATE etf_pcf_components SET quantity=1 WHERE snapshot_id=3;
    """)
    row, = read(db, ['158900'])['rows']
    assert (row['delta'], row['change_price'], row['change_price_day'], row['change_value']) == (-14, 15, '07', -210)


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
