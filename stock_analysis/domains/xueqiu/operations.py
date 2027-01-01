from datetime import date, datetime
from pathlib import Path
import os

from stock_analysis.collection import daily_process
from .parser import ZONE, closed_day, symbol
from .sentiment_storage import DEFAULT_BATCH_SIZE, MAX_BATCH_SIZE

DEFAULT_SENTIMENT_BUDGET = 1000
MAX_SENTIMENT_BUDGET = 10_000
SENTIMENT_BACKFILL = "sentiment_backfill"
DEFAULT_BACKFILL_DAYS = 14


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
    from .sentiment_read import task_status
    return dict(account=status(conn), candidates=stocks, groups=groups, session_present=profile().is_dir(),
                snapshot=dict(latest) if latest else None,
                sentiment={**task_status(conn), "default_budget": DEFAULT_SENTIMENT_BUDGET,
                           "max_budget": MAX_SENTIMENT_BUDGET,
                           "default_batch_size": DEFAULT_BATCH_SIZE, "max_batch_size": MAX_BATCH_SIZE})


def _validate_selection(codes, groups):
    if (not isinstance(codes, list) or not isinstance(groups, list)
            or any(not isinstance(c,str) or symbol(c[2:]) != c for c in codes)
            or any(type(g) is not int or g <= 0 for g in groups)):
        raise ValueError("雪球名单无效")
    return sorted(set(codes)), sorted(set(groups))


def validate(params, scheduled=False):
    if not isinstance(params, dict) or set(params) - {
            "mode","codes","groups","sentiment","sentiment_budget","sentiment_batch_size","sentiment_codes","sentiment_groups",
            "start","end","link_only"}:
        raise ValueError("雪球热度参数无效")
    mode = params.get("mode","incremental")
    if mode != "incremental" and (scheduled or mode not in ("check","review","window",SENTIMENT_BACKFILL)):
        raise ValueError("仅允许按日增量定时")
    codes, groups = _validate_selection(params.get("codes", []), params.get("groups", []))
    ai_codes, ai_groups = _validate_selection(params.get("sentiment_codes", []),params.get("sentiment_groups", []))
    enabled, budget = params.get("sentiment", False), params.get("sentiment_budget", DEFAULT_SENTIMENT_BUDGET)
    batch_size = params.get("sentiment_batch_size", DEFAULT_BATCH_SIZE)
    if type(enabled) is not bool:
        raise ValueError("逐帖分类开关无效")
    if type(budget) is not int or not 1 <= budget <= MAX_SENTIMENT_BUDGET:
        raise ValueError(f"AI 每日预算必须为 1 至 {MAX_SENTIMENT_BUDGET:,} 帖")
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f"每批帖子上限必须为 1 至 {MAX_BATCH_SIZE} 的整数")
    result = dict(mode=mode, codes=codes, groups=groups)
    link_only = params.get("link_only", False)
    if type(link_only) is not bool or ("link_only" in params and mode != SENTIMENT_BACKFILL):
        raise ValueError("仅补链接只适用于手动补历史倾向")
    if link_only:
        result["link_only"] = True
    elif (enabled and mode != "check") or mode == SENTIMENT_BACKFILL:
        result.update(sentiment=True, sentiment_budget=budget, sentiment_batch_size=batch_size,
                      sentiment_codes=ai_codes, sentiment_groups=ai_groups)
    if mode == SENTIMENT_BACKFILL:
        for key in ("start","end"):
            if key in params:
                value = params[key]
                if not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value:
                    raise ValueError("请输入 YYYY-MM-DD 格式的归属日")
                result[key] = value
    elif "start" in params or "end" in params:
        raise ValueError("起止日仅用于补历史倾向")
    return result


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
    if (params["mode"] in ("window", SENTIMENT_BACKFILL) or params.get("sentiment")) and not codes:
        raise ValueError("请选择要处理的关注股票")
    day = closed_day(now or datetime.now(ZONE))
    scope = dict(params, targets=sorted(codes), day=day.isoformat())
    if params["mode"] == SENTIMENT_BACKFILL:
        end = date.fromisoformat(params.get("end",day.isoformat()))
        default_start = date.fromordinal(max(1,end.toordinal()-DEFAULT_BACKFILL_DAYS+1))
        start = date.fromisoformat(params.get("start",default_start.isoformat()))
        if not start <= end <= day:
            raise ValueError("起始日须早于或等于截止日，且截止日必须已闭合")
        scope.update(day=end.isoformat(),start=start.isoformat(),end=end.isoformat())
    if params.get("sentiment"):
        from stock_analysis.infrastructure.runtime_settings import runtime_settings
        from .sentiment_storage import model_version
        ai_codes, ai_groups = params.get("sentiment_codes", []), params.get("sentiment_groups", [])
        requested = set(ai_codes)
        for group in ai_groups:
            requested.update(groups.get(group, ()))
        scope["sentiment_targets"] = sorted(codes & requested if ai_codes or ai_groups else codes)
        scope["sentiment_version"] = model_version(conn) if runtime_settings().models else None
        if params["mode"] == SENTIMENT_BACKFILL:
            if not scope["sentiment_targets"]:
                raise ValueError("AI 名单与所选关注股没有交集")
            if not scope["sentiment_version"]:
                raise ValueError("请先启用 AI 并在 AI 设置中选择模型")
    return daily_process.reserve(conn, "xueqiu_heat", scope)
