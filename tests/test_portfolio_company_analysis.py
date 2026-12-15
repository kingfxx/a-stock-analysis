"""Offline, reproducible checks for operating contribution and invested capital."""
import pytest

from stock_analysis.domains.portfolio.company_history import (
    duration, exposure, intervals, last, quarter, transfers,
)
from stock_analysis.domains.portfolio.company_metrics import build_periods, statement, summarize


def event(day, kind, qty, net=None):
    return dict(event_date=day, event_type=kind, quantity=qty, net_cash=net,
                gross_amount=None, fees=None, source_label='红股入账' if kind == 'stock_credit' else kind)


def test_closed_company_comparison_retains_cash_and_uses_last_account_exit():
    start, end = quarter('2025-01-01'), quarter('2026-06-30')
    histories = []
    for broker, sold in [('甲', '2025-09-29'), ('乙', '2025-10-31')]:
        events = [event('2025-01-01', 'buy', 100, -1000), event(sold, 'sell', 100, 1200)]
        if broker == '甲':
            events += [event('2026-01-05', 'dividend', 0, 12), event('2026-04-02', 'buy', 50, -500),
                       event('2026-04-09', 'sell', 50, 520)]
        history = intervals(events, 0, start, end)
        for row in history.values():
            row.update(broker=broker, security='600000')
        histories.append(history)
    c = dict(code='600000', name='示例', qty=0, history=histories, errors=[], cost=0, market=0)
    facts = {last(q): {'profit': (-1000*(q%4+1), '新浪 lrb')} for q in range(start,end+1)}
    prices = {(str(q//4),q%4):(last(q),10000,10) for q in range(start,end+1)}
    periods = build_periods([c], {'600000':(facts,prices,{})}, {}, start,end,'history','quarter')
    one, two = periods[-2:]
    assert one['rows'] == [] and one['cashOnly'][0]['paid'] == one['total']['paid'] == 12
    assert one['closed'] == [dict(code='600000', name='示例', date='2025-10-31',
                                  prior=-20, profit=0, delta=20)]
    assert one['total']['change'] == one['total']['position'] == 20
    assert two['closed'] == [] and two['rows'][0]['sold'] == 50
    assert periods[3]['rows'][0]['qty'] == 0 and not periods[3]['closed']


def test_weighted_quarter_and_reentry():
    q = quarter('2025-01-01')
    ledger = [event('2025-01-01','buy',1000,-10000), event('2025-01-31','buy',1000,-14000),
              event('2025-03-02','sell',2000,32000), event('2025-03-29','dividend',0,380),
              event('2025-04-10','buy',200,-5100)]
    rows = intervals(ledger, 200, q, q+1)
    row = rows[q]
    assert row['qty'] == 0 and row['paid'] == 380 and row['net'] == -8000
    assert row['cost'] == pytest.approx(34000/3)
    assert exposure([row], 1000000, None) / duration(q) == pytest.approx(.001)
    assert rows[q+1]['cost'] == pytest.approx(5100*82/91)
    assert row['endCost'] == 0 and rows[q+1]['endCost'] == 5100
    with pytest.raises(ValueError):
        intervals(ledger, 300, q, q+1)


def test_end_cost_deducts_sale_and_dividend_but_keeps_average_separate():
    q = quarter('2025-01-01')
    events = [event('2025-01-01','buy',100,-1005), event('2025-02-01','sell',50,1100),
              event('2025-03-01','dividend',0,20), event('2025-03-02','dividend_tax',0,-2)]
    row = intervals(events,50,q,q)[q]
    assert row['endCost'] == -113 and row['basis'] == '流水估算'
    assert row['cost'] == pytest.approx((1005*31 + 502.5*59)/90)


def test_stock_credit_and_same_day_sale():
    q = quarter('2024-01-01')
    assert duration(q) == 91
    rows = intervals([event('2024-01-01','buy',100,-1000),
                      event('2024-02-01','stock_credit',100),
                      event('2024-02-01','sell',100,700)],100,q,q)
    assert rows[q]['cost'] == pytest.approx((31000+30000)/91)
    assert exposure([rows[q]],2000,1000) == pytest.approx(31*.1+60*.05)
    assert exposure([rows[q]],2000,None) is None
    assert intervals([event('2024-01-01','buy',1,-9),event('2024-01-01','sell',1,10)],0,q,q)[q]['cost']==0


def test_statement_zero_loss_and_revision_sources():
    q = quarter('2024-06-30')
    facts = {last(q-1):{'profit': (20,'新浪 lrb'), 'cash': (20,'东财现金流量表 v1')},
             last(q):{'profit': (0,'新浪 gjzb'), 'cash': (10,'新浪 llb'), 'equity':(0,'新浪 fzb')}}
    result = statement(facts,q)
    assert result['profit'] == -20 and result['cash'] is None and result['equity']==0
    assert summarize([dict(profit=0,cost=-1)],False)['per10k'] is None


def test_annual_changes_and_transfers_do_not_double_count():
    start = quarter('2023-01-01')
    end = start+7
    events = [event('2023-01-01','buy',10,-100),event('2024-01-01','buy',10,-120)]
    history = intervals(events,20,start,end)
    for row in history.values():
        row.update(broker='账户', security='600000')
    company = dict(code='600000',name='公司',qty=20,history=[history],errors=[],cost=220,market=260)
    facts, prices = {}, {}
    for q in range(start,end+1):
        facts[last(q)] = {'profit':((q%4+1)*(100 if q < start+4 else 120),'新浪 lrb')}
        prices[str(q//4),q%4] = (last(q),1000,13)
    funds = transfers([event('2023-01-01','bank_transfer_in',0,800),
                       event('2024-05-01','bank_transfer_out',0,-30)],start,end)
    result = build_periods([company],{'600000':(facts,prices,{})},funds,start,end,'current','year')
    a,b = [p['total'] for p in result]
    assert a['profit'] == 4 and b['profit'] == pytest.approx(9.6)
    assert b['operating'] == pytest.approx(.8)
    assert b['change'] == pytest.approx(b['operating']+b['position'])
    assert b['change'] == pytest.approx(b['size']+b['efficiency'])
    assert b['balance']==770 and b['transfer']==-30 and b['net']==120
    assert b['cost']==220 and a['cost']==100
    assert a['fixedProfit']==8
    def view(frequency, append=False):
        return build_periods([company], {'600000':(facts,prices,{})}, funds, start,end-1,'current',frequency,append)
    assert [p['date'] for p in result] == ['2023-12-31', '2024-12-31']
    annual = view('year')
    assert [p['date'] for p in annual] == ['2023-12-31', '2024-09-30']
    assert annual[-1]['total'] == view('ytd')[-1]['total']
    assert annual[-1]['total']['roe'] is None
    assert [p['total']['profit'] for p in view('quarter')] == pytest.approx([1]*4 + [2.4]*3)
    assert [p['total']['profit'] for p in view('ytd')] == pytest.approx([1,2,3,4,2.4,4.8,7.2])
    assert [p['total']['profit'] for p in view('ttm')] == pytest.approx([4,5.4,6.8,8.2])
    ytd = view('year', True)
    assert ytd[-2]['total']['growth'] == pytest.approx(140)
    assert ytd[-2]['total']['change'] == pytest.approx(4.2)
    assert ytd[-1]['ttm'] and ytd[-1]['total']['profit'] == pytest.approx(8.2)
    del facts[last(start+2)]
    assert all(p['total']['profit'] is None for p in view('ttm'))


def test_fixed_comparison_includes_current_company_outside_ledger_coverage():
    q = quarter('2025-03-31')
    row = intervals([event('2025-01-01','buy',100,-400)],100,q,q)[q]
    row.update(broker='早期账户',security='600001')
    companies = [dict(code=code, name=code, qty=100, history=history, errors=[], cost=400, market=500)
                 for code, history in [('600001',[{q:row}]),('600002',[{}])]]
    facts = {last(q):{'profit':(2000,'新浪 lrb')}}
    data = {c['code']:(facts,{('2025',0):(last(q),10000,5)}, {}) for c in companies}
    actual = build_periods(companies,data,{},q,q,'current','quarter')[0]
    assert actual['excluded'] == ['600002']
    assert actual['total']['profit'] == 20 and actual['total']['fixedProfit'] == 40
    fixed = build_periods(companies,data,{},q,q,'fixed','quarter')[0]
    assert fixed['total']['profit'] == 40 and fixed['total']['cost'] == 800
