"""Read published A-share charts from one snapshot per HTTP request."""
from datetime import date
import json

from stock_analysis.domains.financials.payloads import _financial_payload
from stock_analysis.domains.valuation.payloads import _p4_valuation_payload
from stock_analysis.domains.valuation.valuation_transport import compact_valuation
from . import data_contracts as contracts
from .chips import chip_payload
from .collection_operations import StockCollections
from .dashboard_cache import signature
from .price_projection import chip_prices, financial_prices
from .source_parsers import normalize_code, normalize_report_dates
from .stock_library import StockLibrary


class SnapshotChanged(ValueError):
    pass


def _chips(source, code, section):
    cached = source.services()[0].cached(code, section)
    if cached.get('stored_count') or cached.get('empty'):
        return cached
    try:
        legacy = source._read_cache(source.settings.CHIP_CACHE / section / f'{code}.json')
        return chip_payload(legacy, section)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {'rows': [], 'warnings': [f'旧缓存不可用：{exc}']}


def _trend(data, version, raw, qfq):
    if version or raw:
        if data.get('report_date_basis') != contracts.REPORT_DATE_BASIS:
            data = {**data, 'reports': normalize_report_dates(data.get('reports', [])),
                    'report_date_basis': contracts.REPORT_DATE_BASIS}
        data = financial_prices(data, raw, qfq)
    return _financial_payload(data)


def read(service, code, *, defer=False, expected=None):
    """Return page fields, or serialized supplemental panels for a matching trend."""
    if defer and expected is not None:
        raise ValueError('首屏与补充面板不能同时请求')
    code = normalize_code(code)
    db = service.services()[0].db
    with db.shared_reader() as reader:
        source = type(service)(service.settings, initialized_db=reader)
        if expected is None:
            library = StockLibrary(reader)
            status = StockCollections(reader, source).page_status(code)
            page = dict(stock_library=library.read(), unfollowed=library.is_unfollowed(code),
                        cached_stocks=source.cached_stocks(), collection=status)
            defer = (defer and not status['needs_initial'] and not page['unfollowed']
                     and (status.get('operation') or {}).get('status') != 'running')
        fundamentals, dividends, valuations = source.p4_services()
        data = source._financial_with_announcement_state(fundamentals.read(code), reader)
        events = data['dividend_events'] = dividends.read(code)
        data['dividend_basis'] = contracts.DIVIDEND_BASIS if events else None
        version, raw, qfq = source.shared_projection(code)
        if not defer:
            valuation = valuations.read(code, data.get('reports', []))
            chips = {key: _chips(source, code, key) for key in ('shareholders', 'financing')}

    stamp = signature(date.today().isoformat(), code, data, version, raw, qfq)
    if expected is not None and stamp != expected:
        raise SnapshotChanged('股票数据已更新，请重新打开页面')
    cache = service.dashboard_cache
    if expected is None:
        page.update(json.loads(cache.render(code, 'trend', stamp, lambda: _trend(data, version, raw, qfq))))
        page['price_version'] = version
        if defer:
            page['dashboard_snapshot'] = stamp
            return page

    def panels():
        value = _p4_valuation_payload(valuation, raw=raw, qfq=qfq, events=events)
        return dict(valuation=compact_valuation(value),
                    **{key: chip_prices(rows, key, raw, qfq, version) for key, rows in chips.items()})

    body = cache.render(code, 'panels', signature(stamp, valuation, chips), panels)
    if expected is not None:
        return body
    page.update(json.loads(body))
    return page
