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
    for key in ("SCHEDULES", "COLLECTION", "MODELS", "LEGACY_IMPORT"):
        if environ.get("INVESTMENT_" + key, "0") != "0":
            raise RuntimeError(f"NAS 隔离阶段禁止启用 {key}")
    return RuntimeSettings(mode, False, False, False, False)


def require_collection():
    if not runtime_settings().collection:
        raise RuntimeError("NAS 隔离阶段禁止采集")
