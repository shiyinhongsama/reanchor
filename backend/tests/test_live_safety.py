"""实盘安全故障注入：交易所/本地持仓冲突、暂停竞态、平仓重试与零数量。

所有交易所行为均为内存 FakeAdapter；数据库为临时 SQLite，零网络、零真实订单。
"""
import asyncio
import copy
import tempfile
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.infrastructure.exchange.ccxt_gate as gate_mod
from app.infrastructure.models import Base
from app.schemas import ExecutorCreate, ExecutorSignal, ExecutorUpdate
from app.services import execution_trade_service as trade_svc
from app.services import executor_service as svc
from app.services import live_runner as lr
from app.services import settings_service as ss


class FakeSafetyAdapter:
    options = {}
    latest = None

    def __init__(self, *args, **kwargs):
        self.opts = dict(type(self).options)
        self.position = copy.deepcopy(self.opts.get("exchange_position"))
        self.open_calls = 0
        self.close_calls = 0
        self.stop_calls = 0
        self.failed_close_reads = 0
        type(self).latest = self

    async def place_order(self, symbol, side, qty, *, dry_run=True):
        assert dry_run is self.opts.get("dry_run", False)
        if side == "close":
            self.close_calls += 1
            if self.position is None:
                return {"status": "no_position", "dry_run": dry_run}
            result = {"status": "finished", "id": f"close-{self.close_calls}",
                      "fill_price": 106.0, "qty": self.position["qty"], "dry_run": dry_run}
            self.position = None
            return result
        self.open_calls += 1
        side_num = 1 if side == "long" else -1
        if self.position is None:
            self.position = {"side": side_num, "qty": qty, "entry_px": 105.0}
        else:
            self.position["qty"] += qty
        return {"status": "finished", "id": f"open-{self.open_calls}",
                "fill_price": 105.0, "qty": qty, "dry_run": dry_run}

    async def get_position(self, symbol):
        # 第一次平仓已成交，但紧接着的回读失败：第二次平仓应返回 no_position。
        if self.position is None and self.close_calls == 1 \
                and self.failed_close_reads < self.opts.get("close_read_failures", 0):
            self.failed_close_reads += 1
            raise RuntimeError("temporary close readback failure")
        return copy.deepcopy(self.position)

    async def set_stop(self, symbol, stop_px, *, dry_run=True, previous_id=None, previous_px=None):
        self.stop_calls += 1
        if self.opts.get("stop_failures", 0) >= self.stop_calls:
            raise RuntimeError("stop not confirmed")
        if self.position is None:
            return {"status": "no_position", "dry_run": dry_run}
        return {"status": "open", "id": "stop-1", "verified": True, "dry_run": dry_run}

    async def get_equity(self):
        return float(self.opts.get("equity", 10_000.0))

    async def close(self):
        return None


_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
lr.SessionLocal = Session
svc.SessionLocal = Session
gate_mod.CcxtGateAdapter = FakeSafetyAdapter


def _signal(**kw):
    base = dict(executor_id="", symbol="BTCUSDT", timeframe="1d",
                as_of=datetime(2026, 12, 6, tzinfo=timezone.utc),
                position=None, entry_signal=0, exit_signal=False,
                suggested_qty=0.0, suggested_stop=None,
                close=105.0, atr=2.0, slope=1.5, note="test")
    base.update(kw)
    return ExecutorSignal(**base)


async def _live_config(_sf):
    return {"api_key": "k", "api_secret": "s", "sandbox": False, "live_enabled": True}


async def _dry_config(_sf):
    return {"api_key": "", "api_secret": "", "sandbox": False, "live_enabled": False}


async def _new_executor(*, state=None, status="running", symbol="BTCUSDT"):
    async with Session() as s:
        m = await svc.create_executor(s, ExecutorCreate(symbol=symbol, equity_budget=1000))
        m.state = state or {}
        await svc.update_executor(s, m.id, ExecutorUpdate(status=status))
        return m.id


async def _run(signal, options, *, state=None, live=True, pause_during_signal=False,
               conflict_executor=False):
    # 每个故障场景独立：上一个场景用于制造冲突的执行器不能泄漏到下一个场景。
    async with Session() as s:
        previous = await svc.list_executors(s)
        for item in previous:
            item.status = "paused"
        await s.commit()
    eid = await _new_executor(state=state)
    if conflict_executor:
        await _new_executor()
    FakeSafetyAdapter.options = {**options, "dry_run": not live}
    original_compute = svc.compute_signal
    original_config = ss.exchange_config

    async def compute(_s, _eid):
        if pause_during_signal:
            async with Session() as paused:
                await svc.update_executor(paused, eid, ExecutorUpdate(status="paused"))
        return signal

    svc.compute_signal = compute
    ss.exchange_config = _live_config if live else _dry_config
    try:
        result = await lr.tick(eid)
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            logs = await svc.list_signals(s, eid)
            ledger = await trade_svc.list_trades(s, eid)
        return result, model, logs, ledger, FakeSafetyAdapter.latest
    finally:
        svc.compute_signal = original_compute
        ss.exchange_config = original_config


async def test_existing_exchange_position_blocks_open():
    result, model, _logs, _ledger, fake = await _run(
        _signal(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0),
        {"exchange_position": {"side": 1, "qty": 0.5, "entry_px": 100.0}})
    assert result["action"] == "protection_error", result
    assert result["retry_at"] is None, "保护异常不得生成自动补检"
    assert model.status == "paused"
    assert model.state.get("retry") is None
    assert fake.open_calls == 0, "本地空仓但交易所有持仓时不得继续开仓"
    print("existing exchange position blocks open passed")


async def test_exchange_flat_pauses_phantom_local_position():
    state = {"cash": 1000.0, "position": {
        "side": 1, "qty": 0.5, "entry_px": 100.0,
        "entry_stop": 90.0, "current_stop": 95.0, "aligned_bars": 1}}
    result, model, _logs, _ledger, fake = await _run(
        _signal(close=110.0), {"exchange_position": None}, state=state)
    assert result["action"] == "protection_error", result
    assert model.status == "paused"
    assert fake.stop_calls == 0, "交易所已空仓时不得继续重锚 phantom position"
    print("exchange flat pauses phantom local position passed")


async def test_opposite_exchange_position_pauses_before_order():
    state = {"cash": 1000.0, "position": {
        "side": 1, "qty": 0.5, "entry_px": 100.0,
        "entry_stop": 90.0, "current_stop": 95.0, "aligned_bars": 1}}
    result, model, _logs, _ledger, fake = await _run(
        _signal(close=110.0),
        {"exchange_position": {"side": -1, "qty": 0.5, "entry_px": 100.0}}, state=state)
    assert result["action"] == "protection_error", result
    assert model.status == "paused"
    assert fake.stop_calls == 0 and fake.close_calls == 0 and fake.open_calls == 0
    print("opposite exchange position pauses before order passed")


async def test_trailing_stop_failure_pauses_immediately():
    state = {"cash": 1000.0, "position": {
        "side": 1, "qty": 0.5, "entry_px": 100.0,
        "entry_stop": 90.0, "current_stop": 95.0, "aligned_bars": 1}}
    result, model, _logs, _ledger, fake = await _run(
        _signal(close=110.0),
        {"exchange_position": {"side": 1, "qty": 0.5, "entry_px": 100.0},
         "stop_failures": 99}, state=state)
    assert result["action"] == "protection_error", result
    assert model.status == "paused"
    assert fake.stop_calls == 3
    print("trailing stop failure pauses immediately passed")


async def test_zero_qty_signal_does_not_open():
    result, model, _logs, _ledger, fake = await _run(
        _signal(entry_signal=1, suggested_qty=0.0, suggested_stop=99.0), {}, live=False)
    assert result["action"] == "hold", result
    assert model.state.get("position") is None
    assert fake.open_calls == 0 and fake.stop_calls == 0
    print("zero qty signal does not open passed")


async def test_pause_during_signal_blocks_order():
    result, model, _logs, _ledger, fake = await _run(
        _signal(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0), {},
        pause_during_signal=True)
    assert result is None, result
    assert model.status == "paused"
    assert fake.open_calls == 0, "信号计算期间暂停后不得再发单"
    print("pause during signal blocks order passed")


async def test_same_symbol_live_executors_conflict():
    result, model, _logs, _ledger, fake = await _run(
        _signal(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0), {},
        conflict_executor=True)
    assert result["action"] == "protection_error", result
    assert model.status == "paused"
    assert fake.open_calls == 0 and fake.stop_calls == 0
    print("same symbol live executors conflict passed")


async def test_close_retry_preserves_actual_fill_and_order_id():
    state = {"cash": 1000.0, "position": {
        "side": 1, "qty": 0.5, "entry_px": 100.0,
        "entry_stop": 90.0, "current_stop": 95.0, "aligned_bars": 1}}
    result, model, _logs, ledger, fake = await _run(
        _signal(exit_signal=True, slope=-1.0),
        {"exchange_position": {"side": 1, "qty": 0.5, "entry_px": 100.0},
         "close_read_failures": 3}, state=state)  # 首轮三次回读全失败，迫使第二次平仓调用
    assert result["action"] == "close", result
    assert fake.close_calls == 2
    trade = ledger["trades"][0]
    assert trade["status"] == "closed"
    assert trade["exit_px"] == 106.0, trade
    assert trade["exit_order_id"] == "close-1", trade
    print("close retry preserves actual fill and order id passed")


async def _main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await test_existing_exchange_position_blocks_open()
    await test_exchange_flat_pauses_phantom_local_position()
    await test_opposite_exchange_position_pauses_before_order()
    await test_trailing_stop_failure_pauses_immediately()
    await test_zero_qty_signal_does_not_open()
    await test_pause_during_signal_blocks_order()
    await test_same_symbol_live_executors_conflict()
    await test_close_retry_preserves_actual_fill_and_order_id()
    print("live safety tests passed")


if __name__ == "__main__":
    asyncio.run(_main())
