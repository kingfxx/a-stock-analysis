"""Standalone renewal using only the existing Sina calendar request."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from stock_analysis.domains.market.trading_calendar import prepare_calendar
from .index_collection import IndexCollector


def refresh(db, ref, http, today, *, review=False):
    horizon = (today + timedelta(days=45)).isoformat()
    if not review:
        days, _ = prepare_calendar(db)
        if days and min(days) <= today.isoformat():
            last = max(days)
            if last > horizon:
                return 0, f'沪深交易日历覆盖至 {last}，暂不需要联网'
            with db.connection() as conn:
                checked = conn.execute("""SELECT s.obtained_at FROM market_trading_calendar_state c
                    JOIN collection_sources s ON s.id=c.checked_source_id WHERE c.id=1""").fetchone()
            if (last >= today.isoformat() and checked and checked[0] and
                    datetime.fromisoformat(checked[0]).astimezone(ZoneInfo('Asia/Shanghai')).date()==today):
                return 0, f'今日已核验，日历截至 {last}，等待新浪延长覆盖'
    collector = IndexCollector(db,ref,request_collector=http)
    collector.load_calendar(cached=False)
    last = max(collector.trading_days)
    note = '，等待新浪延长覆盖' if last <= horizon else ''
    return len(collector.trading_days), f'新浪沪深交易日历已核验，覆盖至 {last}{note}'

