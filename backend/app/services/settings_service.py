"""运行时设置服务：UI 可改的交易所凭证与实盘开关，DB 覆盖环境变量（免重启）。

- 读取顺序：settings 表 → TP_ 环境变量 → 默认值；
- api_secret 只写不读：GET 只回脱敏 key、has_key/has_secret 标记；
- 更新时 secret 留空 = 保持原值（避免每次改沙盒开关都要重填密钥）；
- 实盘总开关 live_enabled 与凭证同一套覆盖逻辑，live_runner / 手动下单实时读取。
"""
from __future__ import annotations

from sqlalchemy import select

from ..core.config import get_settings
from ..infrastructure.db import SessionLocal
from ..infrastructure.models import SettingModel


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def mask_key(key: str) -> str:
    """脱敏回显：abcd****wxyz；短 key 全打码。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}****{key[-4:]}"


async def exchange_config(sf=None) -> dict:
    """完整运行时配置（含密钥，仅服务端内部使用，禁止直接回前端）。"""
    env = get_settings()
    async with (sf or SessionLocal)() as s:
        rows = await s.execute(select(SettingModel))
        db = {r.key: r.value for r in rows.scalars().all()}
    return {
        "api_key": db.get("gate_api_key") or env.gate_api_key,
        "api_secret": db.get("gate_api_secret") or env.gate_api_secret,
        "sandbox": _bool(db.get("gate_sandbox"), env.gate_sandbox),
        "live_enabled": _bool(db.get("live_enabled"), env.live_enabled),
    }


def public_view(cfg: dict) -> dict:
    """脱敏后的对外视图。"""
    return {
        "api_key_masked": mask_key(cfg["api_key"]),
        "has_key": bool(cfg["api_key"]),
        "has_secret": bool(cfg["api_secret"]),
        "sandbox": cfg["sandbox"],
        "live_enabled": cfg["live_enabled"],
    }


async def _upsert(s, key: str, value: str) -> None:
    row = await s.get(SettingModel, key)
    if row:
        row.value = value
    else:
        s.add(SettingModel(key=key, value=value))


async def save_exchange(api_key: str, api_secret: str, sandbox: bool, sf=None) -> dict:
    """保存交易所凭证；api_secret 留空则保留原值。"""
    async with (sf or SessionLocal)() as s:
        await _upsert(s, "gate_api_key", api_key.strip())
        if api_secret.strip():               # 留空 = 不改动
            await _upsert(s, "gate_api_secret", api_secret.strip())
        await _upsert(s, "gate_sandbox", "1" if sandbox else "0")
        await s.commit()
    return public_view(await exchange_config(sf))


async def set_live(enabled: bool, sf=None) -> dict:
    """实盘总开关（运行时，立即生效）。"""
    async with (sf or SessionLocal)() as s:
        await _upsert(s, "live_enabled", "1" if enabled else "0")
        await s.commit()
    return public_view(await exchange_config(sf))
