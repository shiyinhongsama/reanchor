"""执行器成交流水：开平仓配对、净盈亏与全量统计（临时库，无外网）。"""
import asyncio
import math
import tempfile
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.infrastructure.models import Base
from app.services.execution_trade_service import list_trades, record_close, record_open

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


async def _main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with Session() as s:
        await record_open(s, executor_id="e1", symbol="BTCUSDT", side=1, qty=0.5,
                          entry_px=100.0, entry_fee=0.025, entry_time=T0,
                          entry_bar_time=T0, dry_run=True)
        await record_close(s, executor_id="e1", exit_px=110.0, exit_fee=0.0275,
                           exit_time=T0 + timedelta(days=1),
                           exit_bar_time=T0 + timedelta(days=1),
                           reason="signal_exit")
        # 第二笔为亏损空单：毛盈亏 -20，双边费用 0.41。
        await record_open(s, executor_id="e1", symbol="BTCUSDT", side=-1, qty=2.0,
                          entry_px=200.0, entry_fee=0.2, entry_time=T0 + timedelta(days=2),
                          entry_bar_time=T0 + timedelta(days=2), dry_run=False,
                          entry_order_id="short-open")
        await record_close(s, executor_id="e1", exit_px=210.0, exit_fee=0.21,
                           exit_time=T0 + timedelta(days=3),
                           exit_bar_time=T0 + timedelta(days=3),
                           exit_order_id="short-close", reason="signal_exit")
        # 持有中的交易只计 open_count，不进入胜率和已实现盈亏。
        await record_open(s, executor_id="e1", symbol="BTCUSDT", side=1, qty=1.0,
                          entry_px=300.0, entry_fee=0.15, entry_time=T0 + timedelta(days=4),
                          entry_bar_time=T0 + timedelta(days=4), dry_run=True)

        result = await list_trades(s, "e1", limit=1)
        assert len(result["trades"]) == 1                  # 列表分页
        assert result["trades"][0]["status"] == "open"    # 最新开仓优先
        stats = result["stats"]
        assert stats["open_count"] == 1 and stats["closed_count"] == 2
        assert stats["win_count"] == 1 and stats["loss_count"] == 1
        assert stats["win_rate"] == 0.5
        assert math.isclose(stats["realized_pnl"], 4.9475 - 20.41)
        assert math.isclose(stats["total_fees"], 0.025 + 0.0275 + 0.2 + 0.21)
        assert math.isclose(stats["profit_factor"], 4.9475 / 20.41)
        assert math.isclose(stats["avg_pnl"], (4.9475 - 20.41) / 2)
        assert stats["avg_holding_hours"] == 24.0
        assert stats["long_count"] == 1 and stats["short_count"] == 1
        assert math.isclose(stats["long_pnl"], 4.9475)
        assert math.isclose(stats["short_pnl"], -20.41)

        full = await list_trades(s, "e1", limit=100)
        assert len(full["trades"]) == 3
        closed = {t["entry_order_id"]: t for t in full["trades"] if t["status"] == "closed"}
        long = closed[None]
        short = closed["short-open"]
        assert math.isclose(long["gross_pnl"], 5.0)
        assert math.isclose(long["net_pnl"], 4.9475)
        assert math.isclose(short["gross_pnl"], -20.0)
        assert math.isclose(short["net_pnl"], -20.41)
        assert short["exit_order_id"] == "short-close"
        assert short["dry_run"] is False

        other = await list_trades(s, "other", limit=100)
        assert other["trades"] == [] and other["stats"]["closed_count"] == 0
        assert other["stats"]["win_rate"] is None and other["stats"]["profit_factor"] is None
    print("executor trade tests passed")


if __name__ == "__main__":
    asyncio.run(_main())
