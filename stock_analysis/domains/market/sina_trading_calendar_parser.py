"""Parse Sina's encoded trading calendar with a fixed decoder."""

import re
from datetime import date


def parse_calendar(text, script):
    match = re.search(r'=\s*"([A-Za-z0-9+/=]+)"', text)
    if not match:
        raise ValueError('新浪交易日历结构无效')

    from py_mini_racer import MiniRacer

    decoder = MiniRacer()
    decoder.eval(script)
    dates = decoder.call('d', match[1])
    if not isinstance(dates, list) or not dates or any(not isinstance(value, str) for value in dates):
        raise ValueError('新浪交易日历为空或日期格式无效')
    return {date.fromisoformat(value[:10]).isoformat() for value in dates}
