"""Broker only the explicit entry navigation. Never archive an authentication exchange."""
import requests

from stock_analysis.collection.collection import RequestCollector, ProviderBlocked, begin_batch, finish_batch, parsed_source
from .browser import challenge


class Landing:
    def __init__(self, page, blocked):
        self.page = page
        self.blocked = blocked

    def get(self, url, **kwargs):
        response = requests.Response()
        response._content = b""
        try:
            document = self.page.goto(url, wait_until="domcontentloaded", timeout=25000)
            response.status_code = document.status
            response.challenge = challenge("<title>" + self.page.title() + "</title>")
        except Exception:
            if not self.blocked:
                raise requests.ConnectionError() from None
        if self.blocked:
            _, retry, status = self.blocked[0]
            if not status:
                raise requests.ConnectionError()
            response.status_code = status
            response.challenge = True
            if retry:
                response.headers["Retry-After"] = retry
        return response


def open_landing(page, db, blocked):
    collector = RequestCollector(db, session=Landing(page, blocked))
    batch = begin_batch(db, None, "xueqiu.login", "xueqiu", domain="xueqiu",
                        scope={"evidence_mode":"metadata_only"})
    try:
        response, sid = collector.get(batch, "xueqiu", "xueqiu.Document", "https://www.xueqiu.com/",
            expect="html", evidence_mode="metadata_only",
            healthy_response=lambda r: r.status_code == 200 and "雪球" in page.title() and not blocked)
        if response.status_code != 200:
            parsed_source(db, sid, error="登录入口未加载")
            raise ValueError("登录入口未加载")
        parsed_source(db, sid, fields=["Document"])
    except Exception as exc:
        if isinstance(exc, ProviderBlocked):
            # RequestCollector already persisted the refusal. Do not count it twice.
            blocked.clear()
        finish_batch(db, batch, "failed", error="登录入口未完成")
        raise
    finish_batch(db, batch, "complete")
