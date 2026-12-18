"""引擎冒烟测试：对照研究验证脚本的结果，防移植漂移。"""
from pathlib import Path

import numpy as np
import pandas as pd

from app.domain.sizing import ReanchorStop, SizingConfig, position_size, vt_scalar
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1

WORKSPACE = Path(__file__).resolve().parents[2] / "docs/research/data"


def _daily_bars() -> pd.DataFrame:
    raw = pd.read_csv(WORKSPACE / "btc_1h.csv", parse_dates=["open_time"]).set_index("open_time")
    return (raw.resample("1D", label="right", closed="right")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
            .dropna().reset_index())


def test_engine_reproduces_research_baseline():
    """BTC 日线回调版 v1（5% 风险 + VT25%）修复后年化锚定 +24.9%（±3pp）。"""
    engine = BacktestEngine(
        allow_reversal=True,  # 研究基线保留同信号反手
        strategy=EmaPullbackV1(), params=StrategyParams({"ema_n": 20, "slope_k": 8}),
        sizing=SizingConfig(risk_frac=0.05, vol_target=0.25, max_leverage=3.0, bars_per_year=365.0),
        cost=CostModel(fee=0.0005, slippage=0.0002),
        initial_equity=10_000.0)
    result = engine.run(_daily_bars())
    assert abs(result.metrics["annualized"] - 0.249) < 0.03, result.metrics
    assert result.metrics["trades"] > 30


def test_position_size_respects_leverage_cap():
    cfg = SizingConfig(risk_frac=0.5, max_leverage=3.0)
    # 极小止损距离会触发杠杆截断
    qty = position_size(equity=10_000, entry_price=100, stop_distance=0.1, scalar=2.5, cfg=cfg)
    assert qty == 10_000 * 3.0 / 100


def test_reanchor_stop_never_below_entry_stop():
    s = ReanchorStop(side=1, entry_stop=90.0)
    assert s.update(close=100.0, atr=2.0) == 94.0      # 重锚抬高（100 − 3×2）
    assert s.update(close=80.0, atr=2.0) == 90.0       # 深回撤不破底线
    assert s.hit(high=100, low=89.0)
    assert not s.hit(high=100, low=91.0)


def test_reanchor_v2_peak_trailing_until_aligned():
    """v2：连续同向未满 N 根时峰值跟踪（棘轮只进不退），满 N 根后按收盘重锚。"""
    s = ReanchorStop(side=1, entry_stop=90.0, min_aligned=3)
    assert s.update(close=100.0, atr=2.0, aligned=True) == 94.0   # peak=100 → 100−6
    assert s.update(close=99.0, atr=2.0, aligned=True) == 94.0    # peak 仍 100，棘轮不动
    assert s.update(close=97.0, atr=2.0, aligned=False) == 94.0   # 反向：计数清零，仍棘轮
    assert s.aligned_bars == 0
    assert s.update(close=101.0, atr=2.0, aligned=True) == 95.0   # peak=101 → 101−6
    # 空头镜像
    sh = ReanchorStop(side=-1, entry_stop=110.0, min_aligned=2)
    assert sh.update(close=100.0, atr=2.0, aligned=True) == 106.0
    assert sh.update(close=99.0, atr=2.0, aligned=True) == 105.0  # 满 2 根 → 收盘重锚 99+6
    # v2 棘轮语义：同向满 N 根后价格回落不再放松止损（v1 会重锚回落）
    s3 = ReanchorStop(side=1, entry_stop=90.0, min_aligned=2)
    s3.update(close=100.0, atr=2.0, aligned=True)                     # 94（峰值跟踪）
    assert s3.update(close=104.0, atr=2.0, aligned=True) == 98.0      # 满 2 根：104−6
    assert s3.update(close=96.0, atr=2.0, aligned=True) == 98.0       # 回落不放松（v1 会回 90）


def test_engine_v2_mode_runs():
    """reanchor_min_bars=3（v2）锚定研究基准：BTC 年化 +25.3%（±3pp）。"""
    engine = BacktestEngine(
        allow_reversal=True,  # 研究基线保留同信号反手
        strategy=EmaPullbackV1(), params=StrategyParams({"ema_n": 20, "slope_k": 8, "reanchor_min_bars": 3}),
        sizing=SizingConfig(risk_frac=0.05, vol_target=0.25, max_leverage=3.0, bars_per_year=365.0),
        cost=CostModel(fee=0.0005, slippage=0.0002),
        initial_equity=10_000.0)
    result = engine.run(_daily_bars())
    assert abs(result.metrics["annualized"] - 0.253) < 0.03, result.metrics
    assert result.metrics["trades"] > 20


class _OneShotLongStrategy:
    """固定在 t=2 开盘做多，用于隔离初始止损的数据口径。"""

    def prepare(self, bars, params):
        d = bars.copy()
        d["atr"] = 2.0
        return d

    def entry_signal(self, bars, t, params):
        return 1 if t == 2 else 0

    def exit_signal(self, bars, t, pos_side, params):
        return False


def _initial_stop_run(execution_close: float):
    bars = pd.DataFrame({
        "open_time": pd.date_range("2024-01-01", periods=6, freq="1h", tz="UTC"),
        "open": [100.0] * 6,
        "high": [101.0, 101.0, max(101.0, execution_close + 1), 101.0, 101.0, 101.0],
        "low": [99.0] * 6,
        "close": [100.0, 100.0, execution_close, 100.0, 100.0, 100.0],
        "volume": [1.0] * 6,
    })
    engine = BacktestEngine(
        strategy=_OneShotLongStrategy(), params=StrategyParams({"atr_mult": 3.0}),
        sizing=SizingConfig(risk_frac=0.01, max_leverage=1.0, vol_target=0.0,
                            bars_per_year=8760.0),
        cost=CostModel(fee=0.0001, slippage=0.0), initial_equity=1_000.0, warmup=1)
    return engine.run(bars)


def test_initial_stop_uses_signal_close_not_execution_close():
    first = _initial_stop_run(execution_close=100.0)
    changed = _initial_stop_run(execution_close=140.0)
    # 信号 bar（t-1）收盘 100、ATR=2，初始止损必须为 100-3×2=94。
    assert first.trades.iloc[0]["entry_stop"] == 94.0
    assert changed.trades.iloc[0]["entry_stop"] == 94.0


if __name__ == "__main__":
    test_engine_reproduces_research_baseline()
    test_position_size_respects_leverage_cap()
    test_reanchor_stop_never_below_entry_stop()
    test_reanchor_v2_peak_trailing_until_aligned()
    test_engine_v2_mode_runs()
    test_initial_stop_uses_signal_close_not_execution_close()
    print("all smoke tests passed")
