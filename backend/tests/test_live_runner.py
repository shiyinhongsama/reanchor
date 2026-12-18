"""实盘调度器测试：tick 状态机（open/trail/close/熔断）+ 触发时刻对齐。

运行：PYTHONPATH=. python tests/test_live_runner.py
"""
import asyncio
import tempfile
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.infrastructure.exchange.ccxt_gate as gate_mod
from app.infrastructure.models import Base, EquitySnapshotModel
from app.schemas import ExecutorCreate, ExecutorSignal
from app.services import executor_service as svc
from app.services import execution_trade_service as trade_svc
from app.services import live_runner as lr
from sqlalchemy import select

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
lr.SessionLocal = Session          # tick 内部用 SessionLocal，替换为测试库


class FakeAdapter:
    calls: list = []

    def __init__(self, *a, **kw): pass

    async def place_order(self, symbol, side, qty, *, dry_run=True):
        self.calls.append(("order", symbol, side, qty, dry_run))
        return {"status": "simulated"}

    async def set_stop(self, symbol, stop_px, *, dry_run=True):
        self.calls.append(("stop", symbol, stop_px, dry_run))
        return {"status": "simulated"}

    async def close(self): pass


gate_mod.CcxtGateAdapter = FakeAdapter     # tick/compute_signal 均为调用点延迟导入


def _sig(**kw):
    base = dict(executor_id="", symbol="BTCUSDT", timeframe="1d",
                as_of=datetime(2026, 11, 22, tzinfo=timezone.utc),
                position=None, entry_signal=0, exit_signal=False,
                suggested_qty=0.0, suggested_stop=None,
                close=105.0, atr=2.0, slope=1.5, note="test")
    base.update(kw)
    return ExecutorSignal(**base)


def test_retry_policy():
    from app.services import executor_retry as retry_policy

    now = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)
    assert retry_policy.closed_bar_open_at("1d", now) == datetime(
        2026, 12, 17, 0, 0, tzinfo=timezone.utc)
    assert retry_policy.closed_bar_open_at("1w", now) == datetime(
        2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    first = retry_policy.build_retry_state(None, "1d", "network down", now)
    assert first["bar_open_time"] == "2026-12-17T00:00:00+00:00"
    assert first["next_retry_at"] == "2026-12-18T02:05:00+00:00"
    assert first["failed_attempts"] == 1
    second = retry_policy.build_retry_state(first, "1d", "still down", now)
    assert second["failed_attempts"] == 2
    assert second["last_error"] == "still down"
    old = dict(first, bar_open_time="2026-12-16T00:00:00+00:00", failed_attempts=2)
    assert retry_policy.build_retry_state(old, "1d", "new bar", now)["failed_attempts"] == 1


def test_fire_time_alignment():
    test_retry_policy()
    now = datetime(2026, 11, 22, 12, 0, 3, tzinfo=timezone.utc)
    t1m = lr.next_fire_after("1m", now)
    assert (t1m - now).total_seconds() == 60 - 3 + 5        # 下一分钟收盘 + 5s
    t1d = lr.next_fire_after("1d", now)
    assert t1d.hour == 0 and t1d.minute == 5 and t1d.day == 23   # 次日 00:05 UTC
    assert lr.close_offset_s(60) == 5 and lr.close_offset_s(86400) == 300


async def _tick_state_machine():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with Session() as s:
        m = await svc.create_executor(s, ExecutorCreate(symbol="BTCUSDT", equity_budget=1000))
        eid = m.id
        await svc.update_executor(s, eid, _upd_running())

    # 1) 空仓 + 多头信号 → open，挂初始止损 + 记账（开仓手续费）
    orig = svc.compute_signal
    svc.compute_signal = lambda s, eid: _async(_sig(entry_signal=1, suggested_qty=0.5,
                                                    suggested_stop=99.0))
    try:
        r = await lr.tick(eid)
        assert r["action"] == "open", r
        async with Session() as s:
            m = await svc.get_executor(s, eid)
            pos = m.state["position"]
            assert pos["side"] == 1 and pos["current_stop"] == 99.0
            assert pos["entry_px"] == 105.0
            logs = await svc.list_signals(s, eid)
            assert logs[0]["action"] == "open"
            # 记账：cash = 1000 − 0.5×105×0.0005 = 999.97375，浮盈 0
            assert abs(m.state["cash"] - 999.97375) < 1e-3
            assert abs(m.state["last_equity"] - 999.97) < 0.01
            snaps = await svc.list_equity(s, eid)
            assert len(snaps) == 1 and abs(snaps[0]["equity"] - 999.97375) < 1e-3
            ledger = await trade_svc.list_trades(s, eid)
            assert ledger["stats"]["open_count"] == 1
            assert ledger["trades"][0]["status"] == "open"
            assert ledger["trades"][0]["entry_px"] == 105.0
            assert ledger["trades"][0]["dry_run"] is True
        assert ("order", "BTCUSDT", "long", 0.5, True) in FakeAdapter.calls

        # 2) 持仓 + 斜率同向 → 重锚止损（105 - 3×2 = 99，等于初始 → hold；抬高 close 再试）
        svc.compute_signal = lambda s, eid: _async(_sig(close=110.0, slope=1.5))
        r = await lr.tick(eid)
        assert r["action"] == "trail_stop", r
        async with Session() as s:
            m = await svc.get_executor(s, eid)
            assert m.state["position"]["current_stop"] == 104.0     # 110 - 3×2
            # 浮盈 = 0.5×(110−105) = 2.5 → equity = 999.97375 + 2.5
            assert abs(m.state["last_equity"] - 1002.47) < 0.01
            snaps = await svc.list_equity(s, eid)
            assert len(snaps) == 2 and abs(snaps[-1]["unrealized"] - 2.5) < 1e-3

        # 3) 斜率翻转 → close，清仓 + 已实现盈亏（0.5×(105−105)=0，扣平仓费）
        svc.compute_signal = lambda s, eid: _async(_sig(exit_signal=True, slope=-0.5,
                                                        entry_signal=-1, suggested_qty=0.5, suggested_stop=111.0))
        r = await lr.tick(eid)
        assert r["action"] == "close", r
        async with Session() as s:
            m = await svc.get_executor(s, eid)
            assert m.state["position"] is None
            # cash = 999.97375 − 0.5×105×0.0005 = 999.9475（双边手续费后的净额）
            assert abs(m.state["cash"] - 999.9475) < 1e-3
            assert abs(m.state["last_equity"] - 999.95) < 0.01
            snaps = await svc.list_equity(s, eid)
            assert len(snaps) == 3 and abs(snaps[-1]["unrealized"]) < 1e-3
            ledger = await trade_svc.list_trades(s, eid)
            assert ledger["stats"]["open_count"] == 0
            assert ledger["stats"]["closed_count"] == 1
            assert abs(ledger["trades"][0]["net_pnl"] + 0.0525) < 1e-9
            assert ledger["trades"][0]["close_reason"] == "signal_exit"

        # 4) 连续 3 次异常 → 熔断暂停
        async def _boom(s, eid): raise RuntimeError("network down")
        svc.compute_signal = _boom
        for _ in range(3):
            await lr.tick(eid)
        async with Session() as s:
            m = await svc.get_executor(s, eid)
            assert m.status == "paused" and m.state["consecutive_failures"] == 3
            logs = await svc.list_signals(s, eid)
            assert logs[0]["action"] == "circuit_break"

        # 5) 熔断后 tick 不再执行
        r = await lr.tick(eid)
        assert r is None
    finally:
        svc.compute_signal = orig


async def _retry_state_machine():
    """临时失败可补检；信号消失、周期变化和重复补检不得造成追单。"""
    async with Session() as s:
        m = await svc.create_executor(s, ExecutorCreate(symbol="ETHUSDT", equity_budget=1000))
        eid = m.id
        await svc.update_executor(s, eid, _upd_running())

    orig = svc.compute_signal
    calls = 0

    async def flaky(s, executor_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary market outage")
        return _sig(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0)

    svc.compute_signal = flaky
    try:
        failed = await lr.tick(eid)
        assert failed["action"] == "error" and failed["retry_at"] is not None
        assert lr.runner._scheduler.get_job(f"{eid}:retry") is not None
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            assert model.state["retry"]["failed_attempts"] == 1

        retried = await lr.tick(eid, is_retry=True)
        assert retried["action"] == "open" and calls == 2
        assert lr.runner._scheduler.get_job(f"{eid}:retry") is None
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            assert model.state.get("retry") is None
            assert model.state["position"]["qty"] == 0.5
            assert model.state["consecutive_failures"] == 0
            logs = await svc.list_signals(s, eid)
            assert logs[0]["detail"]["retry_attempt"] == 2
            assert logs[0]["detail"]["retry_of"]

        # 成功后的重复补检直接忽略，不再次调用信号或订单。
        assert await lr.tick(eid, is_retry=True) is None
        assert calls == 2
    finally:
        svc.compute_signal = orig

    async with Session() as s:
        m = await svc.create_executor(s, ExecutorCreate(symbol="SOLUSDT", equity_budget=1000))
        stale_id = m.id
        await svc.update_executor(s, stale_id, _upd_running())

    stale_calls = 0

    async def no_entry(s, executor_id):
        nonlocal stale_calls
        stale_calls += 1
        if stale_calls <= 2:
            raise RuntimeError("temporary")
        return _sig()

    svc.compute_signal = no_entry
    try:
        failed = await lr.tick(stale_id)
        assert failed["retry_at"] is not None
        async with Session() as s:
            model = await svc.get_executor(s, stale_id)
            state = dict(model.state)
            state["retry"] = dict(state["retry"], bar_open_time="2000-01-01T00:00:00+00:00")
            model.state = state
            await s.commit()
        assert await lr.tick(stale_id, is_retry=True) is None
        async with Session() as s:
            model = await svc.get_executor(s, stale_id)
            assert model.state.get("retry") is None
            assert model.state.get("position") is None

        # 同周期重新失败，但补检时信号消失：正常 hold，不追单。
        failed = await lr.tick(stale_id)
        assert failed["retry_at"] is not None
        retried = await lr.tick(stale_id, is_retry=True)
        assert retried["action"] == "hold"
        async with Session() as s:
            model = await svc.get_executor(s, stale_id)
            assert model.state.get("retry") is None
            assert model.state.get("position") is None
    finally:
        svc.compute_signal = orig


def test_retry_job_registration():
    runner = lr.LiveRunner()
    now = datetime.now(timezone.utc)
    retry = lr.retry_policy.build_retry_state(None, "1d", "temporary", now)
    runner._add_retry("executor-1", retry, now=now)
    job = runner._scheduler.get_job("executor-1:retry")
    assert job is not None
    assert job.kwargs == {"is_retry": True}
    assert job.trigger.run_date == datetime.fromisoformat(retry["next_retry_at"])
    assert all(":retry" not in item["executor_id"] for item in runner.jobs())
    runner._remove_retry("executor-1")
    assert runner._scheduler.get_job("executor-1:retry") is None


async def _retry_restart_recovery():
    """重启恢复当前周期补检，清理跨周期状态；停止时移除全部任务。"""
    from datetime import timedelta
    from app.schemas import ExecutorUpdate

    now = datetime.now(timezone.utc)
    current_bar = lr.retry_policy.closed_bar_open_at("1d", now).isoformat()
    valid = {"bar_open_time": current_bar,
             "next_retry_at": (now - timedelta(seconds=1)).isoformat(),
             "failed_attempts": 1, "last_error": "expired but current"}
    stale = dict(valid, bar_open_time="2000-01-01T00:00:00+00:00")
    async with Session() as s:
        active = await svc.create_executor(s, ExecutorCreate(symbol="XRPUSDT", equity_budget=1000))
        old = await svc.create_executor(s, ExecutorCreate(symbol="ADAUSDT", equity_budget=1000))
        await svc.update_executor(s, active.id, _upd_running())
        await svc.update_executor(s, old.id, _upd_running())
        active.state = {"cash": 1000.0, "retry": valid}
        old.state = {"cash": 1000.0, "retry": stale}
        s.add(active)
        s.add(old)
        await s.commit()
        active_id, old_id = active.id, old.id

    runner = lr.LiveRunner()
    await runner.start()
    try:
        job = runner._scheduler.get_job(f"{active_id}:retry")
        assert job is not None and job.trigger.run_date > now
        assert runner._scheduler.get_job(f"{old_id}:retry") is None
        assert all(":retry" not in item["executor_id"] for item in runner.jobs())
        async with Session() as s:
            model = await svc.get_executor(s, old_id)
            assert model.state.get("retry") is None

        async with Session() as s:
            await svc.update_executor(s, active_id, ExecutorUpdate(status="paused"))
        await runner.sync_executor(active_id)
        assert runner._scheduler.get_job(active_id) is None
        assert runner._scheduler.get_job(f"{active_id}:retry") is None
    finally:
        await runner.shutdown()


async def _retry_concurrent_main_task():
    """主任务和补检同时到达时串行执行，最多开仓一次。"""
    async with Session() as s:
        model = await svc.create_executor(s, ExecutorCreate(symbol="BNBUSDT", equity_budget=1000))
        eid = model.id
        await svc.update_executor(s, eid, _upd_running())
        retry = lr.retry_policy.build_retry_state(None, "1d", "temporary", datetime.now(timezone.utc))
        model.state = {"cash": 1000.0, "retry": retry}
        s.add(model)
        await s.commit()

    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    orig = svc.compute_signal

    async def blocking(s, executor_id):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return _sig(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0)

    svc.compute_signal = blocking
    try:
        main = asyncio.create_task(lr.tick(eid))
        await entered.wait()
        retry = asyncio.create_task(lr.tick(eid, is_retry=True))
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(main, retry)
        assert sum(1 for r in results if r and r["action"] == "open") == 1
        assert calls == 1
        async with Session() as s:
            model = await svc.get_executor(s, eid)
            assert model.state["position"]["qty"] == 0.5
            assert model.state.get("retry") is None
    finally:
        svc.compute_signal = orig


def _upd_running():
    from app.schemas import ExecutorUpdate
    return ExecutorUpdate(status="running")


def _async(v):
    async def _r(): return v
    return _r()


async def _main():
    test_fire_time_alignment()
    test_retry_job_registration()
    await _tick_state_machine()
    await _retry_state_machine()
    await _retry_restart_recovery()
    await _retry_concurrent_main_task()
    print("live runner tests passed")


if __name__ == "__main__":
    asyncio.run(_main())
