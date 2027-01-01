"""Entry point for a disposable serial heat collection worker."""
import json
import os
import secrets
import sys
from threading import Thread

from stock_analysis.collection.collection import Cancelled, ProviderBlocked, encoded
from stock_analysis.collection.daily_worker import watch
from stock_analysis.infrastructure.process_coordination import process_lock
from stock_analysis.infrastructure.runtime_settings import require_collection
from stock_analysis.infrastructure.storage import Database, utc_now
from . import profile_guard as guard
from stock_analysis.collection.collection import LoginExpired
from .browser import Browser, LoginRequired, profile
from .operations import directory
from .pipeline import collect
from .source import Source


def secret_key(folder, db):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    path = folder/"author-v1.key"
    with db.connection() as conn:
        existing = guard.key_status(conn, folder)
    if existing is not None:
        return existing
    secret = secrets.token_bytes(32)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
        out.write(secret)
    return secret


def execute(db, ref):
    def cancelled():
        with db.connection() as conn:
            return bool(conn.execute("SELECT cancel_requested FROM collection_operations WHERE operation_id=?",
                                     (ref,)).fetchone()[0])

    with db.connection() as conn:
        scope = json.loads(conn.execute("""SELECT scope_json FROM collection_operations
            WHERE operation_id=? AND task_key='xueqiu_heat' AND status='running'""",(ref,)).fetchone()[0])
    status, error, gaps, http = "failed", None, [], None
    try:
        require_collection()
        with guard.exclusive():
            try:
                if guard.enabled() and guard.state().get("manual_required"):
                    raise LoginRequired("请人工重新登录雪球")
                if not profile().is_dir():
                    raise LoginRequired("请先登录雪球专用浏览器")
                secret = secret_key(directory(), db)
                with Browser(db,profile(),cancelled) as ctx:
                    http = ctx.http
                    gaps = collect(db,ref,scope,Source(ctx,secret))
                    if getattr(ctx, "verified", False):
                        guard.record("valid", True)
                    status = "complete"
            except (LoginExpired, LoginRequired):
                guard.record("expired", True)
                raise
    except Cancelled:
        status = "cancelled"
    except (LoginRequired,ProviderBlocked) as exc:
        error = str(exc)
    except ValueError as exc:
        error = str(exc) if str(exc).startswith(("雪球目录", "雪球挂载", "匿名化密钥", "历史帖子")) else "雪球配置或数据校验失败"
    except ModuleNotFoundError:
        error = "缺少浏览器依赖，请安装 Playwright 和 Chromium"
    except Exception as exc:
        error = "雪球采集未完成，请检查登录、浏览器和来源结构（"+type(exc).__name__+"）"
    with db.connection(write=True) as conn:
        conn.execute("""UPDATE collection_batches SET status=?,finished_at=?,error=?
            WHERE operation_id=? AND status='running'""",(status,utc_now(),error,ref))
        if scope.get("sentiment") and not scope.get("sentiment_version"):
            gaps.append("逐帖分类未入队，模型未启用或未设置")
        elif scope.get("sentiment_targets")==[]:
            gaps.append("逐帖分类未入队，AI 名单与采集名单无交集")
        result = dict(message="、".join(gaps[:5]) or error or status, network_requests=http.requests if http else 0,
                      retries=http.retries if http else 0)
        conn.execute("""UPDATE collection_operations SET status=?,finished_at=?,result_json=?,error=?
            WHERE operation_id=? AND status='running'""",(status,utc_now(),encoded(result),error,ref))
    from .sentiment_storage import expire
    expire(db)


def main():
    pipe = sys.stdin.buffer
    command = json.loads(pipe.readline(65536))
    ref = command.pop("ref")
    if os.name != "nt":
        Thread(target=watch,args=(pipe,),daemon=True).start()
    db = Database(**command)
    with process_lock(db.path,"stock-workers",shared=True):
        execute(db,ref)


if __name__ == "__main__":
    main()
