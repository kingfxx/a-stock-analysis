"""Process policy, deliberately separate from AppSettings' worker paths."""
from dataclasses import dataclass
from os import environ

from stock_analysis.paths import PROJECT_ROOT


@dataclass(frozen=True)
class RuntimeSettings:
    mode: str
    schedules: bool
    collection: bool
    models: bool
    legacy_import: bool

    @property
    def isolated(self):
        return self.mode == "nas"


def runtime_settings():
    image = (PROJECT_ROOT / ".nas-image").exists()
    mode = environ.get("INVESTMENT_MODE", "desktop")
    if mode == "desktop" and not image:
        return RuntimeSettings(mode, True, True, True, True)
    if mode != "nas" or not image:
        raise RuntimeError("运行模式与镜像不匹配")
    if environ.get("INVESTMENT_LEGACY_IMPORT", "0") != "0":
        raise RuntimeError("NAS 隔离阶段禁止启用 LEGACY_IMPORT")
    collection = environ.get("INVESTMENT_COLLECTION", "0")
    schedules = environ.get("INVESTMENT_SCHEDULES", "0")
    models = environ.get("INVESTMENT_MODELS", "0")
    if any(value not in ("0", "1") for value in (collection, schedules, models)):
        raise RuntimeError("NAS 采集、日程和模型开关只能为 0 或 1")
    if schedules == "1" and collection != "1":
        raise RuntimeError("NAS 日程需要先启用采集")
    return RuntimeSettings(mode, schedules == "1", collection == "1", models == "1", False)


def require_collection():
    if not runtime_settings().collection:
        raise RuntimeError("NAS 隔离阶段禁止采集")
