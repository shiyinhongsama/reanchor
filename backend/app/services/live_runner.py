"""实盘执行器调度（设计文档 §4.2）：按执行器 timeframe 在 bar 收盘后触发信号循环。

- 每个 running 执行器一个 IntervalTrigger，start_date 对齐到下一个 bar 收盘点 + 安全偏移；
- tick 状态机：exit → close；flat + entry → open + 挂初始止损；持仓 + 斜率同向 → 重锚止损；
- 连续 3 次失败自动熔断（暂停该执行器，不影响其他执行器）；
- 订单默认 dry_run；TP_LIVE_ENABLED=true 后走 Gate 真实下单（杠杆硬顶 + 实际成交价/量记账）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..domain.sizing import ReanchorStop
from ..domain.timeframes import timeframe_ms
from ..infrastructure.db import SessionLocal
from ..infrastructure.models import EquitySnapshotModel, ExecutorModel, SignalLogModel
from . import executor_service as svc

log = logging.getLogger("live_runner")


def close_offset_s(tf_s: int) -> int:
    """收盘后安全偏移：周期的 1%，夹在 [5s, 300s]（1d → 00:05 UTC，与手册 SOP 一致）。"""
    return min(max(tf_s // 100, 5), 300)


def next_fire_after(timeframe: str, now: datetime | None = None) -> datetime:
    """下一次触发时刻：下一个 bar 收盘点 + 安全偏移。"""
    tf_s = timeframe_ms(timeframe) // 1000
    now = now or datetime.now(timezone.utc)
    boundary = (int(now.timestamp()) // tf_s + 1) * tf_s
    return datetime.fromtimestamp(boundary + close_offset_s(tf_s), tz=timezone.utc)


_ORDER_ATTEMPTS = 3
_RETRY_DELAY_S = 0.2


class ProtectionError(RuntimeError):
    """真实仓位或保护委托状态不确定；必须暂停，禁止下个 tick 盲目重试开仓。"""


async def _confirm_position(adapter, symbol: str, expected_side: int) -> dict | None:
    """回读交易所实际持仓；expected_side=0 表示确认空仓，±1 表示方向及数量核对。"""
    last_error = None
    for attempt in range(_ORDER_ATTEMPTS):
        try:
            pos = await adapter.get_position(symbol)
            if expected_side == 0 and pos is None:
                return None
            if expected_side and pos and int(pos["side"]) == expected_side \
                    and float(pos["qty"]) > 0:
                return pos
            raise RuntimeError(f"交易所持仓与预期不符：expected={expected_side} actual={pos}")
        except Exception as e:  # noqa: BLE001 - 网络错误与状态不符都允许有限重试
            last_error = e
            if attempt + 1 < _ORDER_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_S * (attempt + 1))
    raise RuntimeError(f"持仓核对失败（{_ORDER_ATTEMPTS} 次）：{last_error}") from last_error


async def _set_stop_checked(adapter, symbol: str, stop_px: float, *, dry_run: bool) -> dict:
    """止损必须回读确认；真实单只接受适配器 verified=True 的结果。"""
    if dry_run:
        return await adapter.set_stop(symbol, stop_px, dry_run=True)
    last_error = None
    for attempt in range(_ORDER_ATTEMPTS):
        try:
            result = await adapter.set_stop(symbol, stop_px, dry_run=False)
            if result.get("verified") is not True:
                raise RuntimeError(f"止损委托未回读确认：{result}")
            return result
        except Exception as e:  # noqa: BLE001 - 适配器负责单次挂撤与回读，这里负责有限重试
            last_error = e
            if attempt + 1 < _ORDER_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_S * (attempt + 1))
    raise RuntimeError(f"止损设置失败（{_ORDER_ATTEMPTS} 次）：{last_error}") from last_error


async def _close_checked(adapter, symbol: str, qty: float, *, dry_run: bool) -> dict:
    """平仓请求可重试（适配器按实际持仓 reduce-only 下单），确认空仓才返回。"""
    if dry_run:
        return await adapter.place_order(symbol, "close", qty, dry_run=True)
    last_error = None
    for attempt in range(_ORDER_ATTEMPTS):
        try:
            result = await adapter.place_order(symbol, "close", qty, dry_run=False)
            await _confirm_position(adapter, symbol, 0)
            return result
        except Exception as e:  # noqa: BLE001 - 已请求不等于已成交，必须核对实际持仓
            last_error = e
            if attempt + 1 < _ORDER_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_S * (attempt + 1))
    raise RuntimeError(f"平仓未确认（{_ORDER_ATTEMPTS} 次）：{last_error}") from last_error


async def _open_protected(adapter, symbol: str, side_name: str, qty: float,
                          stop_px: float | None) -> dict:
    """真实开仓请求仅发一次；持仓或初始止损失败时紧急平仓，任何不确定都暂停。"""
    try:
        await adapter.place_order(symbol, side_name, qty, dry_run=False)
        expected_side = 1 if side_name == "long" else -1
        actual = await _confirm_position(adapter, symbol, expected_side)
        if stop_px is not None:
            await _set_stop_checked(adapter, symbol, stop_px, dry_run=False)
        return actual
    except Exception as open_error:  # noqa: BLE001 - 结果未知时先清理，再暂停执行器
        try:
            await _close_checked(adapter, symbol, qty, dry_run=False)
        except Exception as close_error:  # noqa: BLE001
            raise ProtectionError(
                f"开仓保护失败且紧急平仓未确认，请立即检查 Gate 持仓与委托："
                f"{open_error}；cleanup={close_error}") from close_error
        raise ProtectionError(f"开仓保护失败，已紧急平仓并确认空仓：{open_error}") from open_error


async def _record_failure(s: AsyncSession, m: ExecutorModel, err: Exception, *,
                          pause: bool = False, action: str | None = None) -> dict:
    state = json.loads(json.dumps(m.state or {}))   # 必须深拷贝：浅拷贝会就地污染 m.state，
                                                    # 使最终赋值内容相等、SQLAlchemy 跳过 UPDATE
    fails = int(state.get("consecutive_failures", 0)) + 1
    state["consecutive_failures"] = fails
    m.state = json.loads(json.dumps(state))
    action = action or "error"
    if pause or fails >= 3:
        m.status = "paused"            # 熔断：只停这一个执行器
        if not pause:
            action = "circuit_break"
        log.warning("executor %s paused after %d failures: %s", m.id, fails, err)
    s.add(SignalLogModel(executor_id=m.id, bar_time=None, action=action,
                         detail={"error": str(err)[:500]}))
    await s.commit()
    return {"executor_id": m.id, "action": action, "error": str(err)}


async def tick(executor_id: str) -> dict | None:
    """单执行器单次 bar 收盘触发：信号 → 动作 → 落日志。"""
    from ..infrastructure.exchange.ccxt_gate import CcxtGateAdapter   # 延迟导入便于测试替换

    settings = get_settings()
    from . import settings_service as ss        # 延迟导入；SessionLocal 随本模块替换，测试隔离
    cfg = await ss.exchange_config(SessionLocal)  # DB 凭证/实盘开关优先于环境变量
    async with SessionLocal() as s:
        m = await s.get(ExecutorModel, executor_id)
        if not m or m.status != "running":
            return None
        try:
            sig = await svc.compute_signal(s, executor_id)
        except Exception as e:  # noqa: BLE001 - 任何失败都计入熔断
            return await _record_failure(s, m, e)

        dry = not cfg["live_enabled"]
        adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
        try:
            state = json.loads(json.dumps(m.state or {}))   # 深拷贝，原因同上
            if "cash" not in state:                          # 账面钱包：首 tick 以预算初始化
                state["cash"] = float(m.equity_budget)
            cash = float(state["cash"])
            fee_rate = float(settings.default_fee)
            pos = state.get("position")
            action = "hold"

            if pos and sig.exit_signal:                      # 斜率翻转 → 平仓
                r = await _close_checked(adapter, m.symbol, pos["qty"], dry_run=dry)
                # 真实单优先用实际成交均价记账；dry-run 沿用信号收盘价
                fill = (r.get("fill_price") if not dry else None) or sig.close
                if fill and pos.get("entry_px"):
                    fill = float(fill)
                    cash += pos["qty"] * (fill - float(pos["entry_px"])) * int(pos["side"]) \
                        - pos["qty"] * fill * fee_rate       # 已实现盈亏 − 平仓手续费
                state["position"] = None                    # 只有确认交易所空仓后才清本地状态
                action = "close"
            elif not pos and sig.entry_signal:               # 空仓 + 信号 → 开仓 + 初始止损
                side_name = "long" if sig.entry_signal > 0 else "short"
                entry_px = None
                qty = sig.suggested_qty
                if dry:
                    await adapter.place_order(m.symbol, side_name, qty, dry_run=True)
                    if sig.suggested_stop:
                        await _set_stop_checked(adapter, m.symbol, sig.suggested_stop, dry_run=True)
                else:
                    # 开仓不重复发送；以回读的实际方向和数量记账，初始止损确认后才算成功。
                    actual = await _open_protected(
                        adapter, m.symbol, side_name, qty, sig.suggested_stop)
                    entry_px = actual.get("entry_px")
                    qty = actual["qty"]
                entry_px = entry_px or (float(sig.close) if sig.close else None)
                if entry_px:
                    cash -= qty * entry_px * fee_rate        # 开仓手续费
                state["position"] = {
                    "side": sig.entry_signal, "qty": qty,
                    "entry_px": entry_px,
                    "entry_stop": sig.suggested_stop, "current_stop": sig.suggested_stop,
                    "entry_bar": sig.as_of.isoformat(),
                    "aligned_bars": 1,   # 入场信号本身要求斜率同向，与回测引擎对齐
                }
                action = "open"
            elif pos and sig.atr and sig.slope is not None and sig.close:
                # 重锚止损：v1 每根按收盘重锚；v2 需斜率同向满 N 根（其间峰值跟踪）
                aligned = (pos["side"] > 0 and sig.slope > 0) or (pos["side"] < 0 and sig.slope < 0)
                rs = ReanchorStop(int(pos["side"]), float(pos["entry_stop"]),
                                  float(m.params.get("atr_mult", 3.0)),
                                  int(m.params.get("reanchor_min_bars", 1)))
                rs.current = float(pos.get("current_stop", pos["entry_stop"]))
                rs.peak = pos.get("peak")
                rs.aligned_bars = int(pos.get("aligned_bars", 0))
                new_stop = rs.update(sig.close, sig.atr, aligned)
                pos["peak"], pos["aligned_bars"] = rs.peak, rs.aligned_bars
                if new_stop != pos.get("current_stop"):
                    await _set_stop_checked(adapter, m.symbol, new_stop, dry_run=dry)
                    pos["current_stop"] = new_stop
                    action = "trail_stop"

            state["consecutive_failures"] = 0
            state["cash"] = round(cash, 4)
            # 盯市盈亏与权益快照（每 tick 一条，账面口径见 EquitySnapshotModel docstring）
            pos_now = state.get("position")
            unreal = 0.0
            if pos_now and sig.close and pos_now.get("entry_px"):
                unreal = pos_now["qty"] * (float(sig.close) - float(pos_now["entry_px"])) * int(pos_now["side"])
            equity = cash + unreal
            state["last_equity"] = round(equity, 2)
            m.state = json.loads(json.dumps(state))          # 强制 SQLAlchemy 感知变更 + 校验可序列化
            s.add(m)
            s.add(EquitySnapshotModel(
                executor_id=m.id, bar_time=sig.as_of,
                equity=round(equity, 4), cash=round(cash, 4),
                unrealized=round(unreal, 4),
                close=float(sig.close) if sig.close else None))
            s.add(SignalLogModel(
                executor_id=m.id, bar_time=sig.as_of, action=action,
                entry_signal=sig.entry_signal, exit_signal=sig.exit_signal,
                side=(state.get("position") or {}).get("side"),
                qty=sig.suggested_qty or None, stop=sig.suggested_stop,
                atr=sig.atr, slope=sig.slope,
                detail={"close": sig.close, "dry_run": dry, "explain": sig.explain}))
            await s.commit()
            return {"executor_id": m.id, "action": action}
        except ProtectionError as e:
            # 真实仓位/保护状态不确定：立即暂停，不能等连续三次，也不能下个 tick 重复开仓。
            return await _record_failure(s, m, e, pause=True, action="protection_error")
        except Exception as e:  # noqa: BLE001 - 普通失败保留连续三次熔断语义
            return await _record_failure(s, m, e)
        finally:
            await adapter.close()


class LiveRunner:
    """执行器调度器：running 执行器各有自己的 bar 收盘触发任务。"""

    def __init__(self):
        self._scheduler = AsyncIOScheduler(timezone=timezone.utc)
        self._started = False

    async def start(self) -> None:
        async with SessionLocal() as s:
            rows = await s.execute(
                select(ExecutorModel.id, ExecutorModel.timeframe)
                .where(ExecutorModel.status == "running"))
            for eid, tf in rows.all():
                self._add_job(eid, tf)
        self._scheduler.start()
        self._started = True
        log.info("live runner started, %d executor jobs", len(self._scheduler.get_jobs()))

    def _add_job(self, executor_id: str, timeframe: str) -> None:
        self._scheduler.add_job(
            tick,
            trigger=IntervalTrigger(seconds=timeframe_ms(timeframe) // 1000,
                                    start_date=next_fire_after(timeframe)),
            id=executor_id, args=[executor_id],
            replace_existing=True, misfire_grace_time=60)

    def _remove_job(self, executor_id: str) -> None:
        if self._scheduler.get_job(executor_id):
            self._scheduler.remove_job(executor_id)

    async def sync_executor(self, executor_id: str) -> None:
        """执行器状态变更后调用：running 则注册/重置任务，否则摘除。"""
        async with SessionLocal() as s:
            m = await s.get(ExecutorModel, executor_id)
        if not m or m.status != "running":
            self._remove_job(executor_id)
        else:
            self._add_job(m.id, m.timeframe)

    def jobs(self) -> list[dict]:
        return [{"executor_id": j.id,
                 "next_run": j.next_run_time.isoformat() if j.next_run_time else None}
                for j in self._scheduler.get_jobs()]

    async def shutdown(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)


runner = LiveRunner()
