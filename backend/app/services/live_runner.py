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
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..domain.sizing import ReanchorStop
from ..domain.timeframes import timeframe_ms
from ..infrastructure.db import SessionLocal
from ..infrastructure.models import EquitySnapshotModel, ExecutorModel, SignalLogModel
from . import protection_watch
from . import executor_retry as retry_policy
from . import executor_service as svc
from . import execution_trade_service as trade_svc

log = logging.getLogger("live_runner")


def close_offset_s(tf_s: int) -> int:
    """收盘后安全偏移：周期的 1%，夹在 [5s, 300s]（1d → 00:05 UTC，与手册 SOP 一致）。"""
    return min(max(tf_s // 100, 5), 300)


def next_fire_after(timeframe: str, now: datetime | None = None) -> datetime:
    """下一次触发时刻：下一个 bar 收盘点 + 安全偏移。"""
    tf_s = timeframe_ms(timeframe) // 1000
    now = now or datetime.now(timezone.utc)
    closed = retry_policy.closed_bar_open_at(timeframe, now)
    return closed + timedelta(seconds=2 * tf_s + close_offset_s(tf_s))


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


async def _set_stop_checked(adapter, symbol: str, stop_px: float, *, dry_run: bool,
                            previous: dict | None = None) -> dict:
    """止损必须回读确认；真实单只接受适配器 verified=True 的结果。"""
    if dry_run:
        return await adapter.set_stop(symbol, stop_px, dry_run=True)
    last_error = None
    for attempt in range(_ORDER_ATTEMPTS):
        try:
            result = await adapter.set_stop(
                symbol, stop_px, dry_run=False, previous_id=(previous or {}).get("stop_id"),
                previous_px=(previous or {}).get("current_stop"))
            if result.get("verified") is not True or not result.get("id"):
                raise RuntimeError(f"止损委托未回读确认：{result}")
            return result
        except Exception as e:  # noqa: BLE001 - 适配器负责单次挂撤与回读，这里负责有限重试
            last_error = e
            if attempt + 1 < _ORDER_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_S * (attempt + 1))
    raise RuntimeError(f"止损设置失败（{_ORDER_ATTEMPTS} 次）：{last_error}") from last_error


async def _close_checked(adapter, symbol: str, qty: float, *, dry_run: bool) -> dict:
    """平仓请求可重试，确认空仓才返回；保留已成交订单，避免后续 no_position 覆盖。"""
    if dry_run:
        return await adapter.place_order(symbol, "close", qty, dry_run=True)
    last_error = None
    filled_result = None
    for attempt in range(_ORDER_ATTEMPTS):
        try:
            result = await adapter.place_order(symbol, "close", qty, dry_run=False)
            if result.get("id") or result.get("fill_price"):
                filled_result = result
            await _confirm_position(adapter, symbol, 0)
            return filled_result or result
        except Exception as e:  # noqa: BLE001 - 已请求不等于已成交，必须核对实际持仓
            last_error = e
            if attempt + 1 < _ORDER_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_S * (attempt + 1))
    raise ProtectionError(
        f"真实平仓未确认（{_ORDER_ATTEMPTS} 次），已暂停，请检查 Gate 持仓：{last_error}"
    ) from last_error


async def _open_protected(adapter, symbol: str, side_name: str, qty: float,
                          stop_px: float | None) -> dict:
    """真实开仓请求仅发一次；持仓或初始止损失败时紧急平仓，任何不确定都暂停。"""
    try:
        order = await adapter.place_order(symbol, side_name, qty, dry_run=False)
        expected_side = 1 if side_name == "long" else -1
        actual = await _confirm_position(adapter, symbol, expected_side)
        if stop_px is None:
            raise RuntimeError("缺少初始止损价")
        protection = await _set_stop_checked(adapter, symbol, stop_px, dry_run=False)
        actual = dict(actual)
        actual["stop_id"] = str(protection["id"])
        actual["stop_px"] = protection.get("stop_px", stop_px)
        actual["order_id"] = order.get("id")
        actual["fill_price"] = order.get("fill_price") or actual.get("entry_px")
        return actual
    except Exception as open_error:  # noqa: BLE001 - 结果未知时先清理，再暂停执行器
        try:
            await _close_checked(adapter, symbol, qty, dry_run=False)
        except Exception as close_error:  # noqa: BLE001
            raise ProtectionError(
                f"开仓保护失败且紧急平仓未确认，请立即检查 Gate 持仓与委托："
                f"{open_error}；cleanup={close_error}") from close_error
        raise ProtectionError(f"开仓保护失败，已紧急平仓并确认空仓：{open_error}") from open_error


async def _preflight_live(s: AsyncSession, m: ExecutorModel, adapter) -> None:
    """任何信号和订单之前，核对真实持仓及同合约执行器冲突。"""
    conflict = await s.scalar(
        select(ExecutorModel.id).where(
            ExecutorModel.symbol == m.symbol,
            ExecutorModel.status == "running",
            ExecutorModel.id != m.id,
        ).limit(1))
    if conflict:
        raise ProtectionError(
            f"同一合约已有 running 实盘执行器 {conflict}；为避免互相撤止损，当前执行器已暂停")

    local = (m.state or {}).get("position")
    actual = await adapter.get_position(m.symbol)
    if not local and not actual:
        return
    if local and not actual:
        raise ProtectionError(
            "本地仍记录持仓但交易所已空仓，可能已被外部止损或手动平仓；"
            "已暂停，请核对 Gate 成交后重建本地记录")
    if actual and not local:
        raise ProtectionError(
            f"本地空仓但交易所已有 {actual.get('qty')} 的持仓；已暂停，禁止重复开仓")
    if int(local["side"]) != int(actual["side"]):
        raise ProtectionError(
            f"本地与交易所持仓方向冲突：local={local['side']} actual={actual['side']}")
    local_qty, actual_qty = float(local["qty"]), float(actual["qty"])
    if abs(local_qty - actual_qty) > max(1e-12, abs(actual_qty) * 1e-8):
        raise ProtectionError(
            f"本地与交易所持仓数量不一致：local={local_qty} actual={actual_qty}")


async def _record_failure(s: AsyncSession, m: ExecutorModel, err: Exception, *,
                          pause: bool = False, action: str | None = None) -> dict:
    state = json.loads(json.dumps(m.state or {}))   # 必须深拷贝：浅拷贝会就地污染 m.state，
                                                    # 使最终赋值内容相等、SQLAlchemy 跳过 UPDATE
    fails = int(state.get("consecutive_failures", 0)) + 1
    state["consecutive_failures"] = fails
    action = action or "error"
    retry = None
    if pause or fails >= 3:
        state.pop("retry", None)
        m.status = "paused"            # 熔断：只停这一个执行器
        if not pause:
            action = "circuit_break"
        log.warning("executor %s paused after %d failures: %s", m.id, fails, err)
    else:
        # 只登记可重试普通错误；真实仓位/保护异常在上面立即熔断。
        retry = retry_policy.build_retry_state(
            state.get("retry"), m.timeframe, str(err)[:500], datetime.now(timezone.utc))
        state["retry"] = retry
    m.state = json.loads(json.dumps(state))
    bar_time = datetime.fromisoformat(retry["bar_open_time"]) if retry else None
    s.add(SignalLogModel(
        executor_id=m.id, bar_time=bar_time, action=action,
        detail={"error": str(err)[:500],
                "retry_at": retry["next_retry_at"] if retry else None,
                "failed_attempts": retry["failed_attempts"] if retry else fails,
                "bar_open_time": retry["bar_open_time"] if retry else None}))
    await s.commit()
    return {"executor_id": m.id, "action": action, "error": str(err),
            "retry_at": retry["next_retry_at"] if retry else None}


async def _tick_unlocked(executor_id: str, is_retry: bool = False) -> dict | None:
    """单执行器单次 bar 收盘触发：真实持仓预检 → 信号 → 动作 → 落日志。"""
    from ..infrastructure.exchange.ccxt_gate import CcxtGateAdapter   # 延迟导入便于测试替换

    settings = get_settings()
    from . import settings_service as ss        # 延迟导入；SessionLocal 随本模块替换，测试隔离
    cfg = await ss.exchange_config(SessionLocal)  # DB 凭证/实盘开关优先于环境变量
    async with SessionLocal() as s:
        m = await s.get(ExecutorModel, executor_id)
        if not m or m.status != "running":
            return None
        now = datetime.now(timezone.utc)
        current_bar = retry_policy.closed_bar_open_at(m.timeframe, now).isoformat()
        retry_context = json.loads(json.dumps((m.state or {}).get("retry") or {})) or None
        if is_retry and (not retry_context or retry_context.get("bar_open_time") != current_bar):
            if retry_context:
                state = json.loads(json.dumps(m.state or {}))
                state.pop("retry", None)
                m.state = state
                s.add(m)
                await s.commit()
            return None
        if not is_retry and retry_context and retry_context.get("bar_open_time") != current_bar:
            # 新周期正常任务作废旧补检，不跨周期追单。
            state = json.loads(json.dumps(m.state or {}))
            state.pop("retry", None)
            m.state = state
            s.add(m)
            await s.commit()
            retry_context = None
        dry = not cfg["live_enabled"]
        adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
        try:
            if not dry:
                await _preflight_live(s, m, adapter)
            sig = await svc.compute_signal(s, executor_id)
            # 信号计算可能耗时数秒；用户在期间暂停后，本次 tick 不得继续下单。
            await s.refresh(m)
            if m.status != "running":
                return None

            state = json.loads(json.dumps(m.state or {}))   # 深拷贝，原因同上
            if "cash" not in state:                          # 账面钱包：首 tick 以预算初始化
                state["cash"] = float(m.equity_budget)
            cash = float(state["cash"])
            fee_rate = float(settings.default_fee)
            pos = state.get("position")
            action = "hold"
            if pos and pos.get("entry_px"):
                # 功能上线前的持仓只接续本地状态；不伪造历史订单 ID 或成交均价。
                await trade_svc.ensure_open(
                    s, executor=m, position=pos, dry_run=dry, fee_rate=fee_rate)

            if pos and sig.exit_signal:                      # 斜率翻转 → 平仓
                r = await _close_checked(adapter, m.symbol, pos["qty"], dry_run=dry)
                # 真实单优先用实际成交均价记账；dry-run 沿用信号收盘价
                fill = (r.get("fill_price") if not dry else None) or sig.close
                if fill and pos.get("entry_px"):
                    fill = float(fill)
                    exit_fee = pos["qty"] * fill * fee_rate
                    cash += pos["qty"] * (fill - float(pos["entry_px"])) * int(pos["side"]) \
                        - exit_fee                             # 已实现盈亏 − 平仓手续费
                    await trade_svc.record_close(
                        s, executor_id=m.id, exit_px=fill, exit_fee=exit_fee,
                        exit_time=datetime.now(timezone.utc), exit_bar_time=sig.as_of,
                        exit_order_id=r.get("id"), reason="signal_exit")
                state["position"] = None                    # 只有确认交易所空仓后才清本地状态
                action = "close"
            elif not pos and sig.entry_signal and sig.suggested_qty > 0 \
                    and sig.suggested_stop and sig.suggested_stop > 0:
                # 数量或保护价无效时保持空仓，绝不提交无保护/零数量订单。
                side_name = "long" if sig.entry_signal > 0 else "short"
                entry_px = None
                entry_order_id = None
                qty = sig.suggested_qty
                if dry:
                    order = await adapter.place_order(m.symbol, side_name, qty, dry_run=True)
                    entry_order_id = order.get("id")
                    await _set_stop_checked(adapter, m.symbol, sig.suggested_stop, dry_run=True)
                else:
                    # 开仓不重复发送；以回读的实际方向和数量记账，初始止损确认后才算成功。
                    actual = await _open_protected(
                        adapter, m.symbol, side_name, qty, sig.suggested_stop)
                    entry_px = actual.get("fill_price") or actual.get("entry_px")
                    entry_order_id = actual.get("order_id")
                    qty = actual["qty"]
                entry_px = entry_px or (float(sig.close) if sig.close else None)
                if entry_px:
                    entry_fee = qty * entry_px * fee_rate
                    cash -= entry_fee                         # 开仓手续费
                initial_stop = sig.suggested_stop if dry else actual["stop_px"]
                state["position"] = {
                    "stop_id": None if dry else actual["stop_id"],
                    "side": sig.entry_signal, "qty": qty,
                    "entry_px": entry_px,
                    "entry_stop": initial_stop, "current_stop": initial_stop,
                    "entry_bar": sig.as_of.isoformat(),
                    "aligned_bars": 1,   # 入场信号本身要求斜率同向，与回测引擎对齐
                }
                sizing = {**getattr(sig, "sizing", {}), "suggested": sig.suggested_qty,
                          "qty": qty, "fill": entry_px, "notional": qty * entry_px if entry_px else None,
                          "contracts": abs(actual["contracts"]) if not dry and "contracts" in actual else None,
                          "quanto": actual.get("quanto") if not dry else None}
                state["position"]["sizing"] = sizing
                if entry_px:
                    # 先持久化已确认持仓，再写成交记录，避免账本异常导致下个 tick 重复开仓。
                    m.state = json.loads(json.dumps(state))
                    s.add(m)
                    await trade_svc.record_open(
                        s, executor_id=m.id, symbol=m.symbol, side=sig.entry_signal,
                        qty=qty, entry_px=entry_px, entry_fee=entry_fee,
                        entry_time=datetime.now(timezone.utc), entry_bar_time=sig.as_of,
                        dry_run=dry, entry_order_id=entry_order_id)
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
                    try:
                        protection = await _set_stop_checked(
                            adapter, m.symbol, new_stop, dry_run=dry, previous=pos)
                    except Exception as e:
                        if not dry:
                            raise ProtectionError(
                                f"真实持仓止损重锚未确认，已暂停，请检查 Gate 委托：{e}") from e
                        raise
                    if not dry:
                        if not pos.get("stop_id"):
                            pos["legacy_stop_unmanaged"] = True
                        pos["stop_id"] = str(protection["id"])
                    pos["current_stop"] = protection.get("stop_px", new_stop)
                    action = "trail_stop"

            state["consecutive_failures"] = 0
            state.pop("retry", None)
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
            detail = {"close": sig.close, "dry_run": dry, "explain": sig.explain}
            if pos_now and pos_now.get("stop_id"):
                detail["stop_id"] = pos_now["stop_id"]
            if action == "open":
                detail["sizing"] = sizing
            if is_retry and retry_context:
                detail["retry_attempt"] = int(retry_context["failed_attempts"]) + 1
                detail["retry_of"] = retry_context["bar_open_time"]
            s.add(SignalLogModel(
                executor_id=m.id, bar_time=sig.as_of, action=action,
                entry_signal=sig.entry_signal, exit_signal=sig.exit_signal,
                side=(state.get("position") or {}).get("side"),
                qty=sig.suggested_qty or None,
                stop=pos_now["current_stop"] if pos_now else sig.suggested_stop,
                atr=sig.atr, slope=sig.slope, detail=detail))
            await s.commit()
            runner._remove_retry(executor_id)
            return {"executor_id": m.id, "action": action}
        except ProtectionError as e:
            # 真实仓位/保护状态不确定：立即暂停，不能等连续三次，也不能下个 tick 重复开仓。
            result = await _record_failure(s, m, e, pause=True, action="protection_error")
            runner._remove_retry(executor_id)
            return result
        except Exception as e:  # noqa: BLE001 - 普通失败保留连续三次熔断语义
            result = await _record_failure(s, m, e)
            retry = (m.state or {}).get("retry")
            if result.get("retry_at") and retry:
                runner._add_retry(executor_id, retry)
            else:
                runner._remove_retry(executor_id)
            return result
        finally:
            await adapter.close()


_TICK_LOCKS: dict[str, asyncio.Lock] = {}


async def tick(executor_id: str, is_retry: bool = False) -> dict | None:
    """主任务与补检共用执行器级锁，避免单实例内并发交易。"""
    lock = _TICK_LOCKS.setdefault(executor_id, asyncio.Lock())
    async with lock:
        return await _tick_unlocked(executor_id, is_retry=is_retry)


class LiveRunner:
    """执行器调度器：主任务按 bar 收盘触发，普通失败可注册一次性补检。"""

    def __init__(self):
        self._scheduler = AsyncIOScheduler(timezone=timezone.utc)
        self._started = False

    async def start(self) -> None:
        now = datetime.now(timezone.utc)
        async with SessionLocal() as s:
            rows = await s.execute(
                select(ExecutorModel).where(ExecutorModel.status == "running"))
            dirty = False
            for m in rows.scalars():
                self._add_job(m.id, m.timeframe)
                retry = (m.state or {}).get("retry")
                if not retry:
                    continue
                current_bar = retry_policy.closed_bar_open_at(m.timeframe, now).isoformat()
                if retry.get("bar_open_time") == current_bar:
                    self._add_retry(m.id, retry, now=now)
                else:
                    state = json.loads(json.dumps(m.state or {}))
                    state.pop("retry", None)
                    m.state = state
                    s.add(m)
                    dirty = True
            if dirty:
                await s.commit()
        self._scheduler.add_job(
            protection_watch.poll, "interval", seconds=60, args=[SessionLocal],
            id="protection-watch", next_run_time=now + timedelta(seconds=1),
            max_instances=1, coalesce=True, replace_existing=True)
        self._scheduler.start()
        self._started = True
        log.info("live runner started, %d executor jobs", len(self.jobs()))

    def _add_job(self, executor_id: str, timeframe: str) -> None:
        self._scheduler.add_job(
            tick,
            trigger=IntervalTrigger(seconds=timeframe_ms(timeframe) // 1000,
                                    start_date=next_fire_after(timeframe)),
            id=executor_id, args=[executor_id],
            replace_existing=True, misfire_grace_time=60)

    def _add_retry(self, executor_id: str, retry: dict,
                   now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        run_at = datetime.fromisoformat(retry["next_retry_at"])
        if run_at <= now:
            # 服务重启后，当前周期内已过期的补检立即恢复；跨周期由 start/状态机剔除。
            run_at = now + timedelta(seconds=1)
        self._scheduler.add_job(
            tick, trigger=DateTrigger(run_date=run_at), id=f"{executor_id}:retry",
            args=[executor_id], kwargs={"is_retry": True},
            replace_existing=True, misfire_grace_time=60)

    def _remove_job(self, executor_id: str) -> None:
        if self._scheduler.get_job(executor_id):
            self._scheduler.remove_job(executor_id)

    def _remove_retry(self, executor_id: str) -> None:
        job_id = f"{executor_id}:retry"
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)

    async def sync_executor(self, executor_id: str) -> None:
        """执行器状态变更后调用：running 则注册/重置任务，否则摘除。"""
        async with SessionLocal() as s:
            m = await s.get(ExecutorModel, executor_id)
            if not m or m.status != "running":
                self._remove_job(executor_id)
                self._remove_retry(executor_id)
                return
            self._add_job(m.id, m.timeframe)
            retry = (m.state or {}).get("retry")
            current_bar = retry_policy.closed_bar_open_at(
                m.timeframe, datetime.now(timezone.utc)).isoformat()
            if retry and retry.get("bar_open_time") == current_bar:
                self._add_retry(m.id, retry)
            else:
                self._remove_retry(m.id)
                if retry:
                    state = json.loads(json.dumps(m.state or {}))
                    state.pop("retry", None)
                    m.state = state
                    s.add(m)
                    await s.commit()

    def jobs(self) -> list[dict]:
        return [{"executor_id": j.id,
                 "next_run": j.next_run_time.isoformat() if j.next_run_time else None}
                for j in self._scheduler.get_jobs() if j.id != "protection-watch" and not j.id.endswith(":retry")]

    async def shutdown(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)
            self._started = False


runner = LiveRunner()
