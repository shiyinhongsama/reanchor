"""独立只读巡检。单实例内按持仓缓存，不修改执行器或触发交易。"""
import asyncio
import logging
import math
from datetime import datetime, timezone

from sqlalchemy import select

from ..infrastructure.exchange.ccxt_gate import CcxtGateAdapter
from ..infrastructure.models import ExecutorModel
from .settings_service import exchange_config

log = logging.getLogger(__name__)
_cache = {}


async def inspect_position(adapter, m):
    local = m.state["position"]
    pos = await adapter.get_position(m.symbol)
    if not pos or pos["side"] != local["side"] or not math.isclose(
            pos["qty"], local["qty"], rel_tol=1e-8, abs_tol=1e-12):
        return {"status": "mismatch"}
    order = await adapter.find_stop(m.symbol, pos["contracts"], local["current_stop"], local.get("stop_id"))
    result = {
        "status": "verified" if order else "missing",
        "stop_kind": ("position" if order.get("order_type") else "conditional") if order else None,
        "managed": bool(local.get("stop_id") and order),
        "legacy_stop_unmanaged": bool(local.get("legacy_stop_unmanaged")),
        "stop_id": str(order["id"]) if order else None,
        "trigger": float(order["trigger"]["price"]) if order else None,
        "covered": abs(pos["contracts"]) if order else 0,
        "contracts": abs(pos["contracts"]), "mode": pos["mode"],
        "margin": pos["margin"], "value": pos["value"], "leverage": pos["leverage"],
        "leverage_warning": pos["leverage"] > m.max_leverage,
    }
    try:
        equity = await asyncio.wait_for(adapter.get_equity(), timeout=4)
    except Exception:
        equity = None  # 账户接口失败不覆盖已核实的保护单
    result["equity"] = equity
    if m.equity_mode == "account_pct":
        result["allocated"] = equity * m.equity_pct if equity is not None else None
    else:
        result["allocated"] = m.state.get("last_equity", m.equity_budget)
    return result


def _key(m):
    p = (m.state or {}).get("position") or {}
    return (m.symbol, p.get("entry_bar"), p.get("side"), p.get("qty"),
            p.get("current_stop"), p.get("stop_id"), m.max_leverage, m.equity_mode, m.equity_pct)


def snapshot(m):
    cached = _cache.get(m.id)
    if not cached or cached[0] != _key(m):
        return None
    _, checked, result = cached
    if (datetime.now(timezone.utc) - checked).total_seconds() > 150:
        result = {"status": "stale"}
    return {**result, "checked_at": checked.isoformat()}


async def poll(sf):
    cfg = await exchange_config(sf)
    if not cfg["live_enabled"]:
        _cache.clear()
        return
    async with sf() as s:
        rows = [m for m in await s.scalars(select(ExecutorModel))
                if (m.state or {}).get("position")]
    for key in _cache.keys() - {m.id for m in rows}:
        _cache.pop(key)
    if not rows:
        return
    adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
    try:
        for m in rows:
            try:
                result = await asyncio.wait_for(inspect_position(adapter, m), timeout=15)
            except Exception:
                result = {"status": "unknown"}
            previous = snapshot(m)
            if result["status"] != "verified" or result.get("leverage_warning"):
                level = logging.WARNING if result["status"] == "verified" else logging.ERROR
                if not previous or previous["status"] != result["status"] or (
                        previous.get("leverage_warning") != result.get("leverage_warning")):
                    log.log(level, "请核查 Gate %s %s 保护=%s 交易所杠杆=%s 策略上限=%s",
                            m.id, m.symbol, result["status"], result.get("leverage"), m.max_leverage)
            _cache[m.id] = (_key(m), datetime.now(timezone.utc), result)
    finally:
        await adapter.close()
