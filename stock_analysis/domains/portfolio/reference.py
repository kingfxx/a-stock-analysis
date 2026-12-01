"""Read portfolio market dates and ETF tracking-index references."""

from datetime import date

from stock_analysis.domains.indices.index_prices import read_prices
from stock_analysis.domains.indices.index_repository import read_valuation_observations
from stock_analysis.domains.valuation.position_reference import summarize_position_metric


ETF_INDEXES = {
    ('sh', '510300'): ('cn:000300', '沪深300'),
    ('sh', '512100'): ('cn:000852', '中证1000'),
    ('sz', '159352'): ('cn:000510', '中证A500'),
}
ETF_INDEX_METRICS = (
    ('pe', 'pe_rolling', 'csindex', 'history.rolling', 'daily', '中证指数 · 历史滚动 PE · 日度'),
    ('pb', 'pb', 'legu', 'pb.ordinary', 'monthly', '乐咕 · 普通 PB · 月度'),
    ('dividend_yield', 'dividend_yield', 'csindex', 'dashboard', 'daily', '中证指数 · 每日板块估值 · 日度'),
)


def local_market_days(db, start, end):
    rows = read_prices(db, index_code='cn:000300', provider='csindex', series_key='history.points',
                       frequency='daily', return_type='unspecified', fields=('close',),
                       start=start, end=end)
    return [row['observation_date'] for row in rows if row['close'] is not None]


def previous_market_day(db, day):
    start = date.fromordinal(max(1, date.fromisoformat(day).toordinal() - 15))
    sessions = local_market_days(db, start.isoformat(), day)
    return sessions[-2] if len(sessions) >= 2 and sessions[-1] == day else None


def read_etf_index_reference(db, index, as_of):
    code, name = index
    valuation = {}
    for metric, field, provider, series, frequency, source in ETF_INDEX_METRICS:
        rows = read_valuation_observations(db, code=code, provider=provider, series=series,
                                           metric=field, frequency=frequency, as_of=as_of)
        points = [{'date': row['observation_date'], metric: row[field]} for row in rows]
        summary = summarize_position_metric(points, metric, as_of, observed=True, allow_partial_history=True)
        if summary['value'] is not None:
            valuation[metric] = {**summary, 'source': source}
    return {'tracking_index': {'code': code, 'name': name}, 'valuation': valuation} if valuation else None
