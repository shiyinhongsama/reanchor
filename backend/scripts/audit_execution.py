"""离线对照同信号只平仓与研究反手。只读仓库内小时线，不初始化交易所或数据库。"""
from pathlib import Path

import pandas as pd

from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from app.strategies.ema_trend_v1 import EmaTrendV1


def main():
    data = Path(__file__).resolve().parents[2] / "docs/research/data"
    for symbol in ("btc", "ethusdt", "solusdt"):
        raw = pd.read_csv(data / f"{symbol}_1h.csv", parse_dates=["open_time"]).set_index("open_time")
        assert raw.index.is_unique and raw.index.is_monotonic_increasing
        daily = raw.resample("1D")
        bars = daily.agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
        bars = bars.loc[daily.close.count() == 24].reset_index()
        print(symbol, len(bars), bars.open_time.iloc[0], bars.open_time.iloc[-1])
        cases = [(EmaPullbackV1, .25), (EmaTrendV1, .25)]
        if symbol == "ethusdt":
            cases.append((EmaPullbackV1, 1.25))
        for strategy, target in cases:
            for reverse in (False, True):
                result = BacktestEngine(strategy(), StrategyParams(),
                                        SizingConfig(vol_target=target), CostModel(),
                                        allow_reversal=reverse).run(bars)
                trades = result.trades
                residual = trades.pnl.sum() - (result.equity.iloc[-1] - 10_000)
                assert abs(residual) < 1e-7, residual
                flips = (trades.entry_time == trades.exit_time.shift()).sum()
                assert reverse or not flips
                print(strategy.name, target, "研究反手" if reverse else "只平仓", len(trades), int(flips),
                      f"年化 {result.metrics['annualized']:.2%}",
                      f"最大回撤 {result.metrics['max_drawdown']:.2%}",
                      f"账差 {residual:.8f}")


if __name__ == "__main__":
    main()
