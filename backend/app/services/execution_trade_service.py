"""执行器成交流水与绩效统计。

账本只接收 live_runner 已确认的开平仓结果，不自行访问交易所。
一笔交易一行：开仓建立 open 记录，平仓更新为 closed，避免从信号日志猜测配对。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..infrastructure.models import ExecutionTradeModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _parse_time(value: str | None) -> datetime:
    if not value:
        return _now()
    parsed = datetime.fromisoformat(value)
    return _as_utc(parsed)


async def _latest_open(session: AsyncSession, executor_id: str) -> ExecutionTradeModel | None:
    return (await session.scalars(
        select(ExecutionTradeModel)
        .where(ExecutionTradeModel.executor_id == executor_id,
               ExecutionTradeModel.status == "open")
        .order_by(ExecutionTradeModel.entry_time.desc())
        .limit(1))).first()


async def record_open(session: AsyncSession, *, executor_id: str, symbol: str,
                      side: int, qty: float, entry_px: float, entry_fee: float,
                      entry_time: datetime, entry_bar_time: datetime | None,
                      dry_run: bool, entry_order_id: str | None = None,
                      backfilled: bool = False) -> ExecutionTradeModel:
    """记录一笔已确认开仓；调用方负责先确认真实持仓与初始保护。"""
    trade = ExecutionTradeModel(
        id=uuid.uuid4().hex[:12], executor_id=executor_id, symbol=symbol,
        side=int(side), qty=float(qty), status="open", dry_run=bool(dry_run),
        backfilled=bool(backfilled), entry_time=entry_time,
        entry_bar_time=entry_bar_time, entry_px=float(entry_px),
        entry_fee=float(entry_fee),
        entry_order_id=str(entry_order_id) if entry_order_id is not None else None)
    session.add(trade)
    await session.commit()
    return trade


async def ensure_open(session: AsyncSession, *, executor, position: dict,
                      dry_run: bool, fee_rate: float) -> ExecutionTradeModel:
    """为功能上线前已存在的持仓接续账本，不补造未知的开仓订单 ID。"""
    existing = await _latest_open(session, executor.id)
    if existing is not None:
        return existing
    entry_bar = _parse_time(position.get("entry_bar"))
    entry_px = float(position["entry_px"])
    qty = float(position["qty"])
    return await record_open(
        session, executor_id=executor.id, symbol=executor.symbol,
        side=int(position["side"]), qty=qty, entry_px=entry_px,
        entry_fee=qty * entry_px * float(fee_rate), entry_time=entry_bar,
        entry_bar_time=entry_bar, dry_run=dry_run, backfilled=True)


async def record_close(session: AsyncSession, *, executor_id: str,
                       exit_px: float, exit_fee: float, exit_time: datetime,
                       exit_bar_time: datetime | None, reason: str,
                       exit_order_id: str | None = None) -> ExecutionTradeModel:
    """平仓确认后补齐当前 open 记录并计算净盈亏。"""
    trade = await _latest_open(session, executor_id)
    if trade is None:
        raise LookupError(f"执行器 {executor_id} 没有可平仓的开放交易")
    gross = trade.qty * (float(exit_px) - trade.entry_px) * trade.side
    trade.exit_time = exit_time
    trade.exit_bar_time = exit_bar_time
    trade.exit_px = float(exit_px)
    trade.exit_fee = float(exit_fee)
    trade.exit_order_id = str(exit_order_id) if exit_order_id is not None else None
    trade.close_reason = reason
    trade.gross_pnl = gross
    trade.net_pnl = gross - trade.entry_fee - float(exit_fee)
    trade.status = "closed"
    await session.commit()
    return trade


def _serialize(trade: ExecutionTradeModel) -> dict:
    return {
        "id": trade.id, "executor_id": trade.executor_id, "symbol": trade.symbol,
        "side": trade.side, "qty": trade.qty, "status": trade.status,
        "dry_run": trade.dry_run, "backfilled": trade.backfilled,
        "entry_time": trade.entry_time.isoformat() if trade.entry_time else None,
        "entry_bar_time": trade.entry_bar_time.isoformat() if trade.entry_bar_time else None,
        "entry_px": trade.entry_px, "entry_fee": trade.entry_fee,
        "entry_order_id": trade.entry_order_id,
        "exit_time": trade.exit_time.isoformat() if trade.exit_time else None,
        "exit_bar_time": trade.exit_bar_time.isoformat() if trade.exit_bar_time else None,
        "exit_px": trade.exit_px, "exit_fee": trade.exit_fee,
        "exit_order_id": trade.exit_order_id, "close_reason": trade.close_reason,
        "gross_pnl": trade.gross_pnl, "net_pnl": trade.net_pnl,
    }


def _stats(rows: list[ExecutionTradeModel]) -> dict:
    closed = [t for t in rows if t.status == "closed" and t.net_pnl is not None]
    open_count = sum(t.status == "open" for t in rows)
    wins = [t for t in closed if t.net_pnl > 0]
    losses = [t for t in closed if t.net_pnl <= 0]
    gross_profit = sum(t.net_pnl for t in wins)
    gross_loss = abs(sum(t.net_pnl for t in losses))
    hours = [(_as_utc(t.exit_time) - _as_utc(t.entry_time)).total_seconds() / 3600
             for t in closed if t.exit_time and t.entry_time]
    longs = [t for t in closed if t.side > 0]
    shorts = [t for t in closed if t.side < 0]
    return {
        "open_count": open_count, "closed_count": len(closed),
        "win_count": len(wins), "loss_count": len(losses),
        "win_rate": len(wins) / len(closed) if closed else None,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else None,
        "realized_pnl": sum(t.net_pnl for t in closed),
        "total_fees": sum(t.entry_fee + (t.exit_fee or 0.0) for t in closed),
        "avg_pnl": sum(t.net_pnl for t in closed) / len(closed) if closed else None,
        "avg_win": gross_profit / len(wins) if wins else None,
        "avg_loss": -gross_loss / len(losses) if losses else None,
        "avg_holding_hours": sum(hours) / len(hours) if hours else None,
        "long_count": len(longs), "short_count": len(shorts),
        "long_pnl": sum(t.net_pnl for t in longs),
        "short_pnl": sum(t.net_pnl for t in shorts),
    }


async def list_trades(session: AsyncSession, executor_id: str, limit: int = 100) -> dict:
    """列表按开仓时间倒序；统计独立基于全部记录，不受 limit 影响。"""
    rows = list((await session.scalars(
        select(ExecutionTradeModel)
        .where(ExecutionTradeModel.executor_id == executor_id)
        .order_by(ExecutionTradeModel.entry_time.desc(),
                  ExecutionTradeModel.id.desc()))).all())
    return {"trades": [_serialize(t) for t in rows[:limit]], "stats": _stats(rows)}
