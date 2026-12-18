"""交易纪律回归。固定行情、单次信号、无网络。"""
import asyncio
import math
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd

from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.infrastructure.exchange.ccxt_gate import CcxtGateAdapter
from app.services import bars_service, live_runner
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from app.strategies.ema_trend_v1 import EmaTrendV1


class Signals:
    def __init__(self, side=1, reverse=False):
        self.side = side
        self.reverse = reverse

    def prepare(self, bars, params):
        return bars.assign(atr=2.0)

    def entry_signal(self, bars, t, params):
        if t == 1:
            return self.side
        return -self.side if self.reverse and t == 2 else 0

    def exit_signal(self, bars, t, side, params):
        return self.reverse and t == 2


def bars(freq="1D", periods=3):
    times = pd.date_range("2024-01-01", periods=periods + 1, freq=freq, tz="UTC")[1:]
    return pd.DataFrame(dict(open_time=times, open=100., high=101., low=99., close=100.))


def engine(strategy, rate=0., **kwargs):
    return BacktestEngine(strategy, StrategyParams(), SizingConfig(vol_target=0),
                          CostModel(fee=.001, slippage=0, funding_per_8h=rate),
                          initial_equity=1000, warmup=1, **kwargs)


def test_reversal():
    d = bars()
    assert len(engine(Signals(reverse=True)).run(d).trades) == 1
    r = engine(Signals(reverse=True), allow_reversal=True).run(d)
    assert list(r.trades.side) == ["long", "short"]
    assert r.trades.iloc[0].exit_time == r.trades.iloc[1].entry_time
    assert math.isclose(r.trades.pnl.sum(), r.equity.iloc[-1] - 1000)


def test_stops_and_gaps():
    for side in (1, -1):
        frame = bars()
        gap = 100 - side * 10
        frame.loc[2, ["open", "high", "low", "close"]] = gap
        tr = engine(Signals(side)).run(frame).trades.iloc[0]
        assert tr.entry_stop == 100 - side * 6
        assert tr.exit_px == gap and tr.reason == "atr_stop"
        frame.loc[1, ["open", "high", "low", "close"]] = gap
        tr = engine(Signals(side)).run(frame).trades.iloc[0]
        assert tr.entry_time == tr.exit_time and tr.exit_px == gap


def test_invalid_stop():
    d = bars()
    d.loc[0, "close"] = 5.
    assert engine(Signals()).run(d).trades.empty


def test_fees():
    r = engine(Signals()).run(bars())
    trade = r.trades.iloc[0]
    assert math.isclose(trade.pnl, r.equity.iloc[-1] - 1000)
    assert math.isclose(trade.entry_fee + trade.exit_fee, -trade.pnl)
    assert math.isclose(r.metrics["total_return"], trade.pnl / 1000)
    assert math.isclose(r.metrics["max_drawdown"], trade.pnl / 1000)


def test_funding():
    for freq, count in [("15min", 96), ("1h", 24), ("4h", 6), ("12h", 2), ("1D", 1)]:
        frame = bars(freq, count + 1)
        for side, rate in [(1, .001), (-1, .001), (1, -.001)]:
            r = engine(Signals(side), rate).run(frame)
            tr = r.trades.iloc[0]
            assert math.isclose(tr.funding_cost, side * tr.qty * 100 * rate * 3), freq
            assert math.isclose(tr.pnl, r.equity.iloc[-1] - 1000)


def test_insolvent():
    frame = bars(periods=6)
    frame.loc[5, "close"] = 1000.
    r = engine(Signals(), .5).run(frame)
    tr = r.trades.iloc[0]
    assert tr.reason == "insolvent" and tr.exit_px == 100
    assert tr.exit_time == frame.open_time.iloc[2]
    assert math.isclose(tr.pnl, r.equity.iloc[-1] - 1000)


def test_closed():
    frame = bars()
    until = int(frame.open_time.iloc[2].timestamp() * 1000)
    assert len(bars_service.closed_bars(frame, "1d", until)) == 2
    assert len(bars_service.closed_bars(frame, "1d", until - 1)) == 1


def test_weekly():
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    assert live_runner.next_fire_after("1w", now) == datetime(2026, 12, 21, 0, 5, tzinfo=timezone.utc)


def test_two_day():
    adapter = CcxtGateAdapter()
    start = 1704153600  # 2024-01-02 UTC
    rows = [dict(t=start + i * 86400, o=i, h=i+1, l=i-1, c=i+.5) for i in range(5)]
    adapter._ex = AsyncMock()
    adapter._ex.publicFuturesGetSettleCandlesticks.return_value = rows
    d = asyncio.run(adapter.klines("ETHUSDT", "2d", start*1000, (start+5*86400)*1000))
    assert list(d.open) == [0, 2] and list(d.close) == [1.5, 3.5]
    assert d.open_time.iloc[0].timestamp() == start
    adapter._ex.publicFuturesGetSettleCandlesticks.return_value = rows[1:]
    tail = asyncio.run(adapter.klines("ETHUSDT", "2d", (start+86400)*1000, (start+5*86400)*1000))
    assert list(tail.open) == [2] and list(tail.close) == [3.5]


def test_causal():
    d = bars(periods=130)
    d["close"] += np.sin(np.arange(len(d))) * 3
    for strategy in (EmaTrendV1(), EmaPullbackV1()):
        for ma in ("ema", "sma", "wma", "dema", "tema"):
            p = StrategyParams({"ma_type": ma})
            full = strategy.prepare(d, p)
            prefix = strategy.prepare(d.iloc[:100], p)
            pd.testing.assert_frame_equal(prefix, full.iloc[:100])
            assert strategy.entry_signal(prefix, 100, p) == strategy.entry_signal(full, 100, p)
            for side in (-1, 1):
                assert strategy.exit_signal(prefix, 100, side, p) == strategy.exit_signal(full, 100, side, p)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "passed")
