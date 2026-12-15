"""Local, versioned operating facts for a portfolio; amounts in CNY."""
import json
from collections import defaultdict
from math import isfinite

from .financial_storage import decompress_json


FIELDS = {'BIZTOTINCO': 'sales', 'PARENETP': 'profit', 'PARESHARRIGH': 'equity',
          'MANANETR': 'cash', 'ACQUASSETCASH': 'capex'}


def number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def read_facts(conn, exchange, code, start, end):
    args = (exchange, code, start, end)
    facts = defaultdict(dict)
    for row in conn.execute("""
        SELECT report_date, total_operate_income, parent_netprofit, version
        FROM market_financial_income WHERE exchange=? AND security_code=? AND is_latest=1
        AND report_date BETWEEN ? AND ?""", args):
        day, sales, profit, version = row
        for key, value in [('sales', sales), ('profit', profit)]:
            if number(value) is not None:
                facts[day][key] = (number(value), f'东财利润表 v{version}')
    for day, cash, capex, version in conn.execute("""
        SELECT report_date,netcash_operate,construct_long_asset,version
        FROM market_financial_cashflow WHERE exchange=? AND security_code=? AND is_latest=1
        AND report_date BETWEEN ? AND ?""", args):
        for key, value in [('cash', cash), ('capex', capex)]:
            if number(value) is not None:
                facts[day][key] = (number(value), f'东财现金流量表 v{version}')
    for day, kind, raw in conn.execute("""
        SELECT period,report_type,raw_json FROM financial_reports f
        JOIN instruments i ON i.id=f.instrument_id WHERE i.exchange=? AND i.code=?
        AND period BETWEEN ? AND ? AND report_type IN ('gjzb','lrb','fzb','llb')
        AND f.source LIKE 'sina:%' ORDER BY report_type='gjzb'""", args):
        for item in json.loads(decompress_json(raw)).get('data', []):
            field = item.get('item_field')
            if field in FIELDS and (value := number(item.get('item_value'))) is not None:
                facts[day][FIELDS[field]] = (value, f'新浪 {kind}.{field}')
    trades = {}
    for day, shares, price in conn.execute("""
        SELECT trade_date,total_shares,close_price FROM market_trade_snapshot
        WHERE exchange=? AND security_code=? AND is_latest=1 AND trade_date BETWEEN ? AND ?
        ORDER BY trade_date""", args):
        if shares and shares > 0:
            trades[(day[:4], (int(day[5:7])-1)//3)] = (day, shares, number(price))
    dividends = defaultdict(float)
    for period, cash, raw in conn.execute("""
        SELECT report_period,cash_per_ten,d.raw_json FROM dividend_events d
        JOIN instruments i ON i.id=d.instrument_id WHERE exchange=? AND code=?
        AND report_period BETWEEN ? AND ? AND status='implemented'
        AND d.source='eastmoney:RPT_SHAREBONUS_DET' AND ex_dividend_date<=?""", (*args, end)):
        shares = number(json.loads(raw).get('TOTAL_SHARES'))
        if shares and shares > 0 and cash is not None:
            dividends[period] += shares * float(cash) / 10
    return dict(facts), trades, dict(dividends)
