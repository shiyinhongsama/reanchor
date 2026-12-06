"""运行时设置服务：UI 可改的交易所凭证与实盘开关，DB 覆盖环境变量（免重启）。

- 读取顺序：settings 表 → TP_ 环境变量 → 默认值；
- api_secret 只写不读：GET 只回脱敏 key、has_key/has_secret 标记；
- 更新时 secret 留空 = 保持原值（避免每次改沙盒开关都要重填密钥）；
- 有 running 执行器时禁止切换实盘开关、Gate 环境或凭证；配置写入与执行器启停共用锁。
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from ..core.config import get_settings
from ..infrastructure.db import SessionLocal
from ..infrastructure.models import ExecutorModel, SettingModel

# 单实例部署下，配置写入与执行器状态变更必须串行，消除“检查时空仓、提交后启动”的竞态。
config_transition_lock = asyncio.Lock()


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


async def _ensure_no_running(s) -> None:
    """配置切换要求全部暂停且没有本地持仓，避免 dry-run 与真实仓位混用。"""
    executors = list((await s.scalars(select(ExecutorModel))).all())
    running = next((m for m in executors if m.status == "running"), None)
    if running:
        raise ValueError(
            f"执行器 {running.id} 正在运行；请先暂停全部执行器，再修改实盘开关、Gate 环境或 API 凭证")
    positioned = next((m for m in executors if (m.state or {}).get("position")), None)
    if positioned:
        raise ValueError(
            f"执行器 {positioned.id} 仍有本地持仓；请先暂停全部执行器，在 Gate 平仓并处理"
            "本地持仓记录后，再修改实盘开关、Gate 环境或 API 凭证")


async def save_exchange(api_key: str, api_secret: str, sandbox: bool, sf=None) -> dict:
    """保存交易所凭证；secret 留空或所有值均未变化时不视为配置切换。"""
    key = api_key.strip()
    secret = api_secret.strip()
    async with config_transition_lock:
        current = await exchange_config(sf)
        changed = (key != current["api_key"] or sandbox != current["sandbox"]
                   or bool(secret and secret != current["api_secret"]))
        async with (sf or SessionLocal)() as s:
            if changed:
                await _ensure_no_running(s)
            await _upsert(s, "gate_api_key", key)
            if secret:                           # 留空 = 不改动
                await _upsert(s, "gate_api_secret", secret)
            await _upsert(s, "gate_sandbox", "1" if sandbox else "0")
            await s.commit()
    return public_view(await exchange_config(sf))


async def set_live(enabled: bool, sf=None) -> dict:
    """实盘总开关；状态不变时允许保存，实际切换前必须暂停全部执行器。"""
    async with config_transition_lock:
        current = await exchange_config(sf)
        async with (sf or SessionLocal)() as s:
            if enabled != current["live_enabled"]:
                await _ensure_no_running(s)
            await _upsert(s, "live_enabled", "1" if enabled else "0")
            await s.commit()
    return public_view(await exchange_config(sf))
