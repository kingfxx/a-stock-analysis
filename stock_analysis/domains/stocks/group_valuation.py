"""Read the existing local valuation references for a single visible group."""

from datetime import datetime
from zoneinfo import ZoneInfo

from stock_analysis.domains.stocks.stock_library import StockLibrary
from stock_analysis.domains.valuation.local_reference import read_equity_reference


def read_group_valuation(db, group, *, stock_reader, cache):
    day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    with db.shared_reader() as snapshot:
        stocks = StockLibrary(snapshot).stocks_for_group(group)
        revision = cache.revision(snapshot.conn)
        rows = []
        for stock in stocks:
            exchange, code = stock['exchange'], stock['code']
            reference = read_equity_reference(snapshot, exchange, code, day, stock_reader=stock_reader,
                                              cache=cache, revision=revision)
            rows.append({'exchange': exchange, 'code': code, 'valuation': reference['valuation']})
    return {'group': group, 'as_of': day, 'rows': rows}
