"""执行器服务：策略模板 → 执行器实例的 CRUD 与 dry-run 信号计算。

设计决策 #9：策略是无状态模板，执行器持有参数与运行时状态。
回测与实盘共用同一套"执行器配置"概念。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..domain.sizing import SizingConfig, position_size, vt_scalar
from ..domain.strategy import StrategyParams
from ..domain.timeframes import TIMEFRAMES, timeframe_ms
from ..infrastructure.db import SessionLocal
from ..infrastructure.models import ExecutorModel
from ..schemas import ExecutorCreate, ExecutorSignal, ExecutorUpdate
from . import bars_service
from .backtest_runner import STRATEGIES

# 信号与图表共用的预热 bar 数（覆盖 EMA200 + slope_k + ATR + 波动率回看）
WARMUP_BARS = 300


def effective_params(strat_cls, overrides: dict) -> dict:
    """按策略 params_schema 校验并合并默认值；未知参数直接拒绝。"""
    schema = getattr(strat_cls, "params_schema", {})
    unknown = set(overrides) - set(schema)
    if unknown:
        raise ValueError(f"策略 {strat_cls.name} 不接受参数: {sorted(unknown)}")
    eff = {}
    for key, spec in schema.items():
        v = overrides.get(key, spec["default"])
        if spec["type"] == "str":                      # 枚举型参数（如 ma_type）
            v = str(v)
            opts = spec.get("options")
            if opts and v not in opts:
                raise ValueError(f"参数 {key}={v} 不在可选范围 {opts}")
        else:
            try:
                v = int(v) if spec["type"] == "int" else float(v)
            except (TypeError, ValueError):
                raise ValueError(f"参数 {key} 类型错误，期望 {spec['type']}") from None
            if v < spec.get("min", v) or v > spec.get("max", v):
                raise ValueError(f"参数 {key}={v} 超出范围 [{spec.get('min')}, {spec.get('max')}]")
        eff[key] = v
    return eff


def _to_dict(m: ExecutorModel) -> ExecutorModel:
    """触发属性加载（配合 expire_on_commit=False 其实可直接用，这里仅做语义封装）。"""
    return m


async def create_executor(session: AsyncSession, req: ExecutorCreate) -> ExecutorModel:
    strat_cls = STRATEGIES.get(req.strategy)
    if not strat_cls:
        raise ValueError(f"未知策略 {req.strategy}，可选：{list(STRATEGIES)}")
    params = effective_params(strat_cls, req.params)
    m = ExecutorModel(
        id=uuid.uuid4().hex[:12],
        name=req.name or f"{req.strategy}-{req.symbol}-{req.timeframe}",
        strategy_name=req.strategy,
        symbol=req.symbol.upper(),
        timeframe=req.timeframe,
        params=params,
        equity_budget=req.equity_budget,
        equity_mode=req.equity_mode,
        equity_pct=req.equity_pct,
        risk_frac=req.risk_frac,
        vol_target=req.vol_target,
        max_leverage=req.max_leverage,
        status="paused",
        state={},
    )
    session.add(m)
    await session.commit()
    return _to_dict(m)


async def list_executors(session: AsyncSession) -> list[ExecutorModel]:
    rows = await session.scalars(select(ExecutorModel).order_by(ExecutorModel.created_at.desc()))
    return list(rows)


async def latest_signal_map(session: AsyncSession, executor_ids: list[str]) -> dict[str, dict]:
    """每个执行器的最新一条信号（列表页未读高亮用）：两次查询，避免 N+1。"""
    if not executor_ids:
        return {}
    from ..infrastructure.models import SignalLogModel
    max_ids = await session.execute(
        select(SignalLogModel.executor_id, func.max(SignalLogModel.id))
        .where(SignalLogModel.executor_id.in_(executor_ids))
        .group_by(SignalLogModel.executor_id))
    pairs = {ex_id: max_id for ex_id, max_id in max_ids.all() if max_id is not None}
    if not pairs:
        return {}
    rows = await session.scalars(
        select(SignalLogModel).where(SignalLogModel.id.in_(pairs.values())))
    return {r.executor_id: {"id": r.id, "action": r.action,
                            "bar_time": r.bar_time.isoformat() if r.bar_time else None}
            for r in rows}


async def get_executor(session: AsyncSession, executor_id: str) -> ExecutorModel | None:
    return await session.get(ExecutorModel, executor_id)


async def count_by_status(session: AsyncSession, status: str) -> int:
    q = select(func.count()).select_from(ExecutorModel).where(ExecutorModel.status == status)
    return int(await session.scalar(q) or 0)


async def update_executor(session: AsyncSession, executor_id: str,
                          req: ExecutorUpdate) -> ExecutorModel | None:
    from .settings_service import config_transition_lock

    m = await session.get(ExecutorModel, executor_id)
    if not m:
        return None
    data = req.model_dump(exclude_none=True)
    if "params" in data:
        strat_cls = STRATEGIES[m.strategy_name]
        data["params"] = effective_params(strat_cls, data["params"])
    # 与实盘配置写入串行：启动前完成切换，或启动后令配置切换被 running 状态拒绝。
    async with config_transition_lock:
        for k, v in data.items():
            setattr(m, k, v)
        await session.commit()
    return _to_dict(m)


async def delete_executor(session: AsyncSession, executor_id: str) -> ExecutorModel | None:
    """停止执行器。一期：仅标记 stopped；持仓平仓在实盘执行器接入后处理。"""
    m = await session.get(ExecutorModel, executor_id)
    if not m:
        return None
    m.status = "stopped"
    await session.commit()
    return _to_dict(m)


async def purge_executor(session: AsyncSession, executor_id: str) -> ExecutorModel | None:
    """永久删除已停止执行器及本地历史；不触碰交易所持仓或委托。"""
    from sqlalchemy import delete
    from ..infrastructure.models import EquitySnapshotModel, ExecutionTradeModel, SignalLogModel
    m = await session.get(ExecutorModel, executor_id)
    if not m:
        return None
    if m.status != "stopped":
        raise ValueError("仅已停止的执行器可以永久删除")
    for model in (SignalLogModel, EquitySnapshotModel, ExecutionTradeModel):
        await session.execute(delete(model).where(model.executor_id == executor_id))
    await session.delete(m)
    await session.commit()
    return _to_dict(m)


async def list_equity(session: AsyncSession, executor_id: str, limit: int = 2000) -> list[dict]:
    """执行器权益快照时间序列（升序），供前端绘制净值曲线。"""
    from ..infrastructure.models import EquitySnapshotModel
    rows = await session.scalars(
        select(EquitySnapshotModel).where(EquitySnapshotModel.executor_id == executor_id)
        .order_by(EquitySnapshotModel.id.desc()).limit(limit))
    out = []
    for r in reversed(list(rows)):
        out.append({
            "t": (r.bar_time or r.created_at).isoformat(),
            "equity": r.equity, "cash": r.cash, "unrealized": r.unrealized, "close": r.close,
        })
    return out


async def list_signals(session: AsyncSession, executor_id: str, limit: int = 100) -> list[dict]:
    from ..infrastructure.models import SignalLogModel
    rows = await session.scalars(
        select(SignalLogModel).where(SignalLogModel.executor_id == executor_id)
        .order_by(SignalLogModel.id.desc()).limit(limit))
    return [{
        "id": r.id, "bar_time": r.bar_time.isoformat() if r.bar_time else None,
        "action": r.action, "entry_signal": r.entry_signal, "exit_signal": r.exit_signal,
        "side": r.side, "qty": r.qty, "stop": r.stop, "atr": r.atr, "slope": r.slope,
        "detail": r.detail,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rows]


async def compute_signal(session: AsyncSession, executor_id: str) -> ExecutorSignal:
    """dry-run 信号快照：基于最近一根已收盘 K 线，计算下一根开盘应采取的动作。

    防前视纪律：丢弃进行中的最后一根 bar，信号只读已收盘数据。
    定仓基数为账面权益（现金+浮盈），VT 缩放来自最近权益快照的滚动波动率。
    """
    from ..infrastructure.exchange.ccxt_gate import CcxtGateAdapter

    m = await session.get(ExecutorModel, executor_id)
    if not m:
        raise LookupError("executor not found")
    strat_cls = STRATEGIES[m.strategy_name]
    params = effective_params(strat_cls, m.params)

    fetch_tf, bpy = TIMEFRAMES[m.timeframe]
    tf_ms = timeframe_ms(fetch_tf)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    since_ms = now_ms - WARMUP_BARS * tf_ms

    from . import settings_service as ss
    cfg = await ss.exchange_config(SessionLocal)   # 运行时凭证（DB 优先），与 live_runner 一致
    adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
    try:
        bars = await bars_service.get_bars(SessionLocal, adapter, m.symbol,
                                           m.timeframe, since_ms, now_ms)
        # account_pct 模式：读账户实时权益作为定仓基数（只读操作；失败退回账面口径）
        account_equity = None
        if m.equity_mode == "account_pct":
            try:
                account_equity = await adapter.get_equity()
            except Exception:  # noqa: BLE001 - 无凭证或读取失败时退回账面预算，不阻塞信号
                account_equity = None
    finally:
        await adapter.close()

    if len(bars) < 60:
        raise ValueError(f"K 线不足（{len(bars)} 根），无法计算信号")

    # 丢弃进行中的最后一根 bar（开盘时间 + 周期 > 当前时刻）
    eff_tf_ms = timeframe_ms(fetch_tf) if fetch_tf == m.timeframe else timeframe_ms(m.timeframe)
    last_open_ms = int(bars["open_time"].iloc[-1].timestamp() * 1000)
    if last_open_ms + eff_tf_ms > now_ms:
        bars = bars.iloc[:-1].reset_index(drop=True)
    if not len(bars):
        raise ValueError("没有已收盘 K 线，无法计算信号")

    # 原生周期的最后一根必须正好是最近应当收盘的 bar；交易所短暂返回旧行情时
    # 明确失败，禁止 live_runner 按陈旧信号开平仓。2d 为重采样标签，另行跳过该校验。
    last_open_ms = int(bars["open_time"].iloc[-1].timestamp() * 1000)
    if fetch_tf == m.timeframe:
        if m.timeframe == "1w":
            now = pd.Timestamp(now_ms, unit="ms", tz="UTC")
            current_open = (now - pd.Timedelta(days=int(now.weekday()))).normalize()
            expected_open_ms = int((current_open - pd.Timedelta(weeks=1)).timestamp() * 1000)
        else:
            expected_open_ms = (now_ms // eff_tf_ms - 1) * eff_tf_ms
        if last_open_ms != expected_open_ms:
            actual = pd.Timestamp(last_open_ms, unit="ms", tz="UTC").isoformat()
            expected = pd.Timestamp(expected_open_ms, unit="ms", tz="UTC").isoformat()
            raise ValueError(
                f"行情未更新：{m.symbol} {m.timeframe} 最近已收盘 K 线开盘时间应为 "
                f"{expected}，实际为 {actual}；本次不生成交易信号")

    strat = strat_cls()
    sp = StrategyParams(params)
    d = strat.prepare(bars, sp)
    t = len(d)  # 下一根（未发生的）执行 bar；信号函数内部只读 t-1
    entry = strat.entry_signal(d, t, sp)

    pos = (m.state or {}).get("position")
    exit_sig = bool(strat.exit_signal(d, t, int(pos["side"]), sp)) if pos else False

    row = d.iloc[-1]
    atr = float(row.atr) if not np.isnan(row.atr) else None
    slope = float(row.slope) if not np.isnan(row.slope) else None
    close = float(row.close)
    atr_mult = params.get("atr_mult", 3.0)

    # 定仓基数：默认账面权益（现金 + 持仓浮盈），与回测的复利口径一致；无记账历史时退回预算。
    # account_pct 模式：改用「账户实时权益 × 比例」（账户权益已含全部浮盈，不再叠加本执行器浮盈）。
    st = m.state or {}
    cash = float(st.get("cash", m.equity_budget))
    unreal = 0.0
    if pos and pos.get("entry_px"):
        unreal = pos["qty"] * (close - float(pos["entry_px"])) * int(pos["side"])
    equity_now = cash + unreal
    basis_note = f"账面权益 {equity_now:.2f}"
    if m.equity_mode == "account_pct" and account_equity:
        equity_now = account_equity * m.equity_pct
        basis_note = f"账户权益 {account_equity:.2f} × {m.equity_pct:.0%} = {equity_now:.2f}"
    elif m.equity_mode == "account_pct":
        basis_note = f"账户权益读取失败，退回账面权益 {equity_now:.2f}"

    cfg = SizingConfig(risk_frac=m.risk_frac, max_leverage=m.max_leverage,
                       vol_target=m.vol_target, bars_per_year=bpy)
    # VT 缩放：用最近权益快照的滚动波动率（不足 vol_lookback 条时 vt_scalar 内部回退 1.0）
    from ..infrastructure.models import EquitySnapshotModel
    snap_rows = await session.scalars(
        select(EquitySnapshotModel.equity)
        .where(EquitySnapshotModel.executor_id == m.id)
        .order_by(EquitySnapshotModel.id.desc()).limit(cfg.vol_lookback + 1))
    snaps = [float(v) for v in snap_rows][::-1] + [equity_now]
    rets = [snaps[i] / snaps[i - 1] - 1 for i in range(1, len(snaps)) if snaps[i - 1] > 0]
    scalar = vt_scalar(rets, cfg)

    qty, stop = 0.0, None
    if entry and atr:
        qty = position_size(equity_now, close, atr_mult * atr, scalar, cfg)
        stop = close - entry * atr_mult * atr

    # 信号解释卡：策略逐项检查 + 持仓感知结论
    explain = strat.explain(d, t, sp) if hasattr(strat, "explain") else {}
    if pos:
        explain["reason"] = ("斜率翻转，下一根开盘平仓" if exit_sig
                             else "斜率同向，继续持有；止损随重锚跟踪")

    return ExecutorSignal(
        executor_id=m.id, symbol=m.symbol, timeframe=m.timeframe,
        as_of=bars["open_time"].iloc[-1].to_pydatetime(),
        position=pos, entry_signal=entry, exit_signal=exit_sig,
        sizing={"account": account_equity, "fraction": m.equity_pct if m.equity_mode == "account_pct" else None,
                "basis": equity_now, "risk": m.risk_frac, "vt": scalar,
                "distance": atr_mult * atr if atr else None, "cap": m.max_leverage,
                "price": close, "atr": atr, "mult": atr_mult},
        suggested_qty=round(qty, 6),
        suggested_stop=round(stop, 2) if stop else None,
        close=close,
        atr=round(atr, 2) if atr else None,
        slope=round(slope, 4) if slope else None,
        dry_run=True,
        note=f"dry-run：按{basis_note}定仓，VT×{scalar:.2f}；信号基于最近已收盘 bar",
        explain=explain,
    )
