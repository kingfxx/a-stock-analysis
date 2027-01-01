from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
import json
import re


CONTENT_TYPES = ("观点", "新闻／公告", "其他", "无法判断")
STANCES = ("看多", "看空", "中性", "无法判断")
VERSIONS = ("sentiment-v1", "clean-v1", "labels-v1")
REDACTIONS = (
    re.compile(r"(?:https?://|www\.)[^\s<>]+", re.I),
    re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}"),
    re.compile(r"@[^\s@，。,:：]+"),
    re.compile(r"(?<![\d.])(?:\+?86[ -]?)?1[3-9]\d{9}(?![\d.])"),
)


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.suppressed = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.suppressed += 1
        elif tag in ("p", "br", "div", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.suppressed:
            self.suppressed -= 1
        elif tag in ("p", "div", "li"):
            self.parts.append(" ")

    def handle_data(self, text):
        if not self.suppressed:
            self.parts.append(text)


def clean(value):
    if not isinstance(value, str):
        return ""
    parser = PlainText()
    parser.feed(value[:60000])
    text = "".join(parser.parts)
    for pattern in REDACTIONS:
        text = pattern.sub(" ", text)
    return " ".join(text.split())


def _text(row):
    title = clean(row.get("title"))
    body = next((value for field in ("text", "description", "content")
                 if (value := clean(row.get(field)))), "")
    return " ".join(part for part in (title if title not in body else "", body) if part)


@dataclass(frozen=True)
class SentimentInput:
    body: str
    quote: str
    flags: int
    digest: bytes


def sentiment_input(row, ticker):
    body = _text(row)
    ref = row.get("retweet_status")
    quote = _text(ref) if body and isinstance(ref, dict) else ""
    flags = int(len(body) > 2200) | (int(len(quote) > 1000) << 1)
    body, quote = body[:2200], quote[:1000]
    data = json.dumps([ticker, body, quote, flags], ensure_ascii=False, separators=(",", ":"))
    return SentimentInput(body, quote, flags, sha256(data.encode()).digest())


def validated_output(text, count):
    records = json.loads(text)["posts"]
    if (len(records) != count or any(type(row["id"]) is not int for row in records)
            or {row["id"] for row in records} != set(range(1, count + 1))):
        raise ValueError("模型返回的帖子编号不完整或重复")
    results = {}
    for row in records:
        reason = clean(row["reason"])
        if not 0 < len(reason) <= 80:
            raise ValueError("模型判定理由长度无效")
        results[row["id"]] = (CONTENT_TYPES.index(row["kind"]) + 1, STANCES.index(row["stance"]) + 1, reason)
    return results
