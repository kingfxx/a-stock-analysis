"""Stable encodings for Xueqiu post facts (schema 68)."""
from datetime import datetime, timedelta, timezone

from .parser import symbol

KINDS = {"unknown": 0, "independent": 1, "reference": 2}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def ticker_id(ticker):
    if symbol(ticker[2:]) != ticker:
        raise ValueError("Invalid Xueqiu ticker")
    return (1000000 if ticker.startswith("SH") else 2000000) + int(ticker[2:])


def decode_ticker(value):
    market, code = divmod(value, 1000000)
    return {1: "SH", 2: "SZ"}[market] + f"{code:06d}"


def encode_time(stamp):
    return (datetime.fromisoformat(stamp) - _EPOCH) // timedelta(microseconds=1)


def decode_time(value):
    return (_EPOCH + timedelta(microseconds=value)).isoformat() if value is not None else None
