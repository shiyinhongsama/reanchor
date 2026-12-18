"""执行器真实单保护：持仓回读、止损重试、平仓确认与初始保护失败清理。"""
import asyncio
import tempfile
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.infrastructure.exchange.ccxt_gate as gate_mod
from app.infrastructure.models import Base
from app.schemas import ExecutorCreate, ExecutorSignal, ExecutorUpdate
from app.services import executor_service as svc
from app.services import execution_trade_service as trade_svc
from app.services import live_runner as lr
from app.services import settings_service as ss


class FakeProtectionAdapter:
    """按场景模拟交易所最终状态；所有操作只发生在内存。"""
    options = {}
    latest = None

    def __init__(self, *args, **kwargs):
        self.opts = dict(type(self).options)
        self.position = self.opts.get("exchange_position")
        self.stop_attempts = 0
        self.close_attempts = 0
        self.open_attempts = 0
        self.position_reads = 0
        self.confirmation_reads = 0
        type(self).latest = self

    async def place_order(self, symbol, side, qty, *, dry_run=True):
        assert dry_run is False
        if side == "close":
            self.close_attempts += 1
            if self.close_attempts > self.opts.get("close_failures", 0):
                self.position = None
            return {"status": "finished", "id": "close-1", "fill_price": 106.0, "qty": qty}
        self.open_attempts += 1
        self.position = {"side": 1 if side == "long" else -1, "qty": qty, "entry_px": 105.0}
        return {"status": "finished", "id": "open-1", "fill_price": 105.0, "qty": qty}

    async def get_position(self, symbol):
        self.position_reads += 1
        # 本组故障专指开仓后的持仓回读；盘前 preflight 必须成功返回初始空仓。
        if self.open_attempts:
            self.confirmation_reads += 1
            if self.confirmation_reads <= self.opts.get("position_read_failures", 0):
                raise RuntimeError("temporary position read failure")
        return self.position

    async def set_stop(self, symbol, stop_px, *, dry_run=True, previous_id=None, previous_px=None):
        assert dry_run is False
        self.previous_id = previous_id
        self.stop_attempts += 1
        if self.stop_attempts <= self.opts.get("stop_failures", 0):
            raise RuntimeError("stop not confirmed")
        return {"status": "open", "id": "stop-1", "verified": True}

    async def close(self):
        return None


async def _new_executor(running=True):
    async with Session() as s:
        # 场景间隔离，避免上一组 running 执行器触发同合约冲突保护。
        previous = await svc.list_executors(s)
        for item in previous:
            item.status = "paused"
        await s.commit()
        m = await svc.create_executor(s, ExecutorCreate(symbol="BTCUSDT", equity_budget=1000))
        if running:
            await svc.update_executor(s, m.id, ExecutorUpdate(status="running"))
        return m.id


def _signal(**kw):
    base = dict(executor_id="", symbol="BTCUSDT", timeframe="1d",
                as_of=datetime(2026, 11, 28, tzinfo=timezone.utc),
                position=None, entry_signal=0, exit_signal=False,
                suggested_qty=0.0, suggested_stop=None,
                close=105.0, atr=2.0, slope=1.5, note="test")
    base.update(kw)
    return ExecutorSignal(**base)


def _async_value(value):
    async def inner():
        return value
    return inner()


async def _live_config(_sf):
    return {"api_key": "k", "api_secret": "s", "sandbox": False, "live_enabled": True}


async def _run_with(signal, options):
    eid = await _new_executor()
    FakeProtectionAdapter.options = options
    original_compute = svc.compute_signal
    original_config = ss.exchange_config
    svc.compute_signal = lambda s, executor_id: _async_value(signal)
    ss.exchange_config = _live_config
    try:
        result = await lr.tick(eid)
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            logs = await svc.list_signals(s, eid)
        return result, model, logs, FakeProtectionAdapter.latest
    finally:
        svc.compute_signal = original_compute
        ss.exchange_config = original_config


async def test_open_confirms_position_and_retries_stop():
    result, model, _logs, fake = await _run_with(
        _signal(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0),
        {"position_read_failures": 2, "stop_failures": 2})
    assert result["action"] == "open", result
    assert fake.position_reads == 4, fake.position_reads  # 1 次盘前核对 + 3 次开仓后确认
    assert fake.confirmation_reads == 3
    assert fake.stop_attempts == 3, fake.stop_attempts
    assert model.state["position"]["stop_id"] == "stop-1"
    assert model.state["position"]["entry_px"] == 105.0
    async with Session() as s:
        ledger = await trade_svc.list_trades(s, model.id)
        trade = ledger["trades"][0]
        assert trade["status"] == "open" and trade["dry_run"] is False
        assert trade["entry_order_id"] == "open-1"
        assert trade["entry_px"] == 105.0
    print("open position confirmation + stop retry tests passed")


async def test_close_retries_until_exchange_is_flat():
    eid = await _new_executor()
    async with Session() as s:
        m = await svc.get_executor(s, eid)
        m.state = {"cash": 1000.0, "position": {
            "side": 1, "qty": 0.5, "entry_px": 100.0,
            "entry_stop": 90.0, "current_stop": 95.0, "aligned_bars": 1}}
        await s.commit()
    FakeProtectionAdapter.options = {"exchange_position": {
        "side": 1, "qty": 0.5, "entry_px": 100.0}, "close_failures": 1}
    original_compute = svc.compute_signal
    original_config = ss.exchange_config
    svc.compute_signal = lambda s, executor_id: _async_value(_signal(exit_signal=True, slope=-1.0))
    ss.exchange_config = _live_config
    try:
        result = await lr.tick(eid)
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            ledger = await trade_svc.list_trades(s, eid)
        fake = FakeProtectionAdapter.latest
        assert result["action"] == "close", result
        assert fake.close_attempts == 2, fake.close_attempts
        assert model.state["position"] is None
        trade = ledger["trades"][0]
        assert trade["status"] == "closed" and trade["backfilled"] is True
        assert trade["entry_order_id"] is None
        assert trade["exit_order_id"] == "close-1"
        assert trade["entry_px"] == 100.0 and trade["exit_px"] == 106.0
    finally:
        svc.compute_signal = original_compute
        ss.exchange_config = original_config
    print("close confirmation retry tests passed")


async def test_trail_stop_retries_until_verified():
    eid = await _new_executor()
    async with Session() as s:
        m = await svc.get_executor(s, eid)
        m.state = {"cash": 1000.0, "position": {
            "side": 1, "qty": 0.5, "entry_px": 100.0,
            "entry_stop": 90.0, "current_stop": 95.0, "stop_id": "old", "aligned_bars": 1}}
        await s.commit()
    FakeProtectionAdapter.options = {
        "exchange_position": {"side": 1, "qty": 0.5, "entry_px": 100.0},
        "stop_failures": 1}
    original_compute = svc.compute_signal
    original_config = ss.exchange_config
    svc.compute_signal = lambda s, executor_id: _async_value(_signal())
    ss.exchange_config = _live_config
    try:
        result = await lr.tick(eid)
        async with Session() as s:
            model = await svc.get_executor(s, eid)
        fake = FakeProtectionAdapter.latest
        assert result["action"] == "trail_stop", result
        assert fake.stop_attempts == 2, fake.stop_attempts
        assert fake.previous_id == "old" and model.state["position"]["stop_id"] == "stop-1"
        assert model.state["position"]["current_stop"] == 99.0
        assert model.status == "running"
    finally:
        svc.compute_signal = original_compute
        ss.exchange_config = original_config
    print("trail stop confirmation retry tests passed")


async def test_initial_stop_failure_emergency_closes_and_pauses():
    try:
        result, model, logs, fake = await _run_with(
            _signal(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0),
            {"stop_failures": 99})
    except Exception:
        # RED 阶段允许旧实现直接抛错；断言仍必须证明缺少紧急平仓。
        result, model, logs, fake = None, None, None, FakeProtectionAdapter.latest
    assert fake is not None and fake.close_attempts == 1, "初始止损失败后未紧急平仓"
    assert fake.stop_attempts == 3, fake.stop_attempts
    assert result["action"] == "protection_error", result
    assert model.status == "paused"
    assert model.state.get("position") is None
    assert logs[0]["action"] == "protection_error"
    print("initial protection emergency cleanup tests passed")


_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
lr.SessionLocal = Session
svc.SessionLocal = Session
gate_mod.CcxtGateAdapter = FakeProtectionAdapter


async def _main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await test_open_confirms_position_and_retries_stop()
    await test_close_retries_until_exchange_is_flat()
    await test_trail_stop_retries_until_verified()
    await test_initial_stop_failure_emergency_closes_and_pauses()
    print("execution protection tests passed")


if __name__ == "__main__":
    asyncio.run(_main())
