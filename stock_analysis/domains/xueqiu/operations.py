from datetime import datetime
from pathlib import Path
import os

from stock_analysis.collection import daily_process
from .parser import ZONE, closed_day, symbol


def directory():
    if os.environ.get("INVESTMENT_MODE") == "nas":
        return Path("/var/lib/investment-xueqiu")
    return Path.home() / ".investment-xueqiu"


def options(conn):
    from .browser import profile
    from .account import status
    existing = {r[0] for r in conn.execute("""SELECT DISTINCT c.ticker FROM xueqiu_coverage c
        JOIN collection_batches b ON b.id=c.batch_id WHERE c.followed AND b.status='complete'
        AND b.dataset='xueqiu.history' AND (b.coverage_status='complete' OR c.reason='达到可见页上限')""")}
    stocks = [dict(code=r[0], name=r[1], new=r[0] not in existing) for r in conn.execute(
        """SELECT upper(exchange)||code,name FROM instruments WHERE exchange IN ('sh','sz')
           AND code GLOB '[603]*' ORDER BY code""")]
    groups = [dict(id=g[0], name=g[1], codes=g[2].split(',')) for g in conn.execute(
        """SELECT g.id,g.name,group_concat(upper(i.exchange)||i.code)
           FROM stock_groups g JOIN stock_group_members m ON m.group_id=g.id
           JOIN instruments i ON i.id=m.instrument_id WHERE i.exchange IN ('sh','sz')
           AND i.code GLOB '[603]*' AND NOT EXISTS(SELECT 1 FROM stock_unfollowed u WHERE u.instrument_id=i.id)
           GROUP BY g.id""")]
    latest = conn.execute("SELECT obtained_at,day,official FROM xueqiu_rankings ORDER BY source_id DESC LIMIT 1").fetchone()
    return dict(account=status(conn), candidates=stocks, groups=groups, session_present=profile().is_dir(),
                snapshot=dict(latest) if latest else None)


def validate(params, scheduled=False):
    if not isinstance(params, dict) or set(params) - {"mode","codes","groups"}:
        raise ValueError("雪球热度参数无效")
    mode = params.get("mode","incremental")
    if mode != "incremental" and (scheduled or mode not in ("check","review")):
        raise ValueError("仅允许按日增量定时")
    codes, groups = params.get("codes", []), params.get("groups", [])
    if (not isinstance(codes, list) or not isinstance(groups, list)
            or any(not isinstance(c,str) or symbol(c[2:]) != c for c in codes)
            or any(type(g) is not int or g <= 0 for g in groups)):
        raise ValueError("雪球名单无效")
    return dict(mode=mode, codes=sorted(set(codes)), groups=sorted(set(groups)))


def reserve(conn, params, now=None):
    from .profile_guard import admit
    admit(conn)
    opts = options(conn)
    codes = set(params["codes"])
    groups = {g["id"]:g["codes"] for g in opts["groups"]}
    for group in params["groups"]:
        if group not in groups:
            raise ValueError("分组不存在或没有沪深股票")
        codes.update(groups[group])
    if codes - {s["code"] for s in opts["candidates"]}:
        raise ValueError("请选择本地沪深股票")
    day = closed_day(now or datetime.now(ZONE))
    return daily_process.reserve(conn, "xueqiu_heat", dict(params, targets=sorted(codes), day=day.isoformat()))
