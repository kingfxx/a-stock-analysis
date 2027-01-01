from dataclasses import dataclass
from datetime import datetime, time, timedelta
import hashlib
import hmac
import re
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
DAY = 86400000


def boundary(day):
    return int(datetime.combine(day, time(7), ZONE).timestamp()) * 1000


def closed_day(now):
    return (now.astimezone(ZONE) - timedelta(hours=7, days=1)).date()


def symbol(code):
    if not isinstance(code, str) or not re.fullmatch(r"(?:6|0|3)[0-9]{5}", code):
        raise ValueError("仅支持沪深股票")
    return ("SH" if code.startswith("6") else "SZ") + code


def ranking(market, period, rows):
    if (market, period) != ("沪深", "24小时内最热") or len(rows) < 3:
        raise ValueError("榜单范围不符或不足三股")
    result = {}
    for i, (rank, ticker, name) in enumerate(rows, 1):
        if (rank != i or ticker in result or ticker != symbol(ticker[2:])
                or not isinstance(name, str) or not 0 < len(name.strip()) <= 40):
            raise ValueError("榜单名次或股票无效")
        result[ticker] = name.strip()
    return result


@dataclass(frozen=True)
class Post:
    id: int
    created: int
    author: bytes | None
    kind: str
    original: int | None
    author_user_id: int | None = None
    author_screen_name: str | None = None


def positive(value):
    if type(value) is int and 0 < value < 2**63:
        return value
    return None


def discussion(payload, ticker, page, secret):
    if (not isinstance(payload, dict) or payload.get("page") != page or
            payload.get("symbol", ticker) != ticker or not positive(payload.get("maxPage"))
            or page > payload["maxPage"]):
        raise ValueError("讨论页标识异常")
    rows = payload.get("list")
    if not isinstance(rows, list) or not 0 < len(rows) <= 20:
        raise ValueError("讨论空页或容量异常")
    posts = []
    for row in rows:
        if not isinstance(row, dict) or not positive(row.get("id")) or not positive(row.get("created_at")):
            raise ValueError("帖子字段异常")
        user = row.get("user")
        user = user if isinstance(user, dict) else {}
        user_id = positive(user.get("id"))
        uid = positive(row.get("user_id")) or user_id
        name = user.get("screen_name") if uid and user_id in (None, uid) else None
        name = name.strip() if isinstance(name, str) else ""
        if len(name) > 128 or "\x00" in name:
            name = ""
        author = hmac.new(secret, str(uid).encode(), hashlib.sha256).digest() if uid else None
        ref = row.get("retweet_status")
        original = positive(row.get("retweet_status_id")) or positive((ref or {}).get("id"))
        kind = "reference" if original or ref else "independent" if "retweet_status" in row or row.get("retweet_status_id") in (0,-1) else "unknown"
        posts.append(Post(row["id"], row["created_at"], author, kind, original, uid, name or None))
    if not any(p.author for p in posts) or not any(p.kind != "unknown" for p in posts):
        raise ValueError("作者或引用结构缺失")
    return posts, payload["maxPage"]


def unique_page(posts, known):
    """Keep the first source of each post during a single stock scan."""
    fresh = []
    for post in posts:
        if post.id in known:
            if known[post.id] != post.created:
                raise ValueError("同一帖子创建时间冲突")
            continue
        known[post.id] = post.created
        fresh.append(post)
    return fresh


def validate_order(posts, seen, last):
    for post in posts:
        if post.id in seen or not 10**12 <= post.created <= last:
            raise ValueError("动态重复、乱序或时间异常")
        seen.add(post.id)
        last = post.created
    return last
