from multiprocessing import Pool

import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from research import Rule, inputs, out, read, symbols

legs = [(24, 0), (24, 5), (12, 6), (12, 2)]
dates = pd.date_range("2024-05-01", periods=11, freq="3MS", tz="UTC")


def folds(leg):
    h, i = leg
    bars = [read(f, h) for f in inputs]
    p = StrategyParams(
        dict(ema_n=15, slope_k=8, atr_n=14, atr_mult=3.0, reanchor_min_bars=1)
    )
    m = 24 // h
    for k, (start, end) in enumerate(zip(dates, dates[1:])):
        for part, left, right in [
            ("fit", start - pd.DateOffset(years=1), start),
            ("oos", start, end),
            ("cost", start, end),
        ]:
            series = []
            for b in bars:
                a = b[b.open_time < right]
                warm = int((a.open_time < left).sum())
                cost = (
                    CostModel(slippage=0.001, funding_per_8h=0.0001)
                    if part == "cost"
                    else CostModel()
                )
                r = BacktestEngine(
                    EmaPullbackV1() if i == 0 else Rule(i),
                    p,
                    SizingConfig(vol_target=1.25, bars_per_year=365 * m),
                    cost,
                    warmup=warm,
                    bar_ms=h * 3600000,
                    allow_reversal=False,
                ).run(a)
                assert (
                    r.equity.index[0] == left
                    and r.equity.index[-1] + pd.Timedelta(hours=h) == right
                )
                np.testing.assert_allclose(
                    r.trades.pnl.sum() if len(r.trades) else 0,
                    r.equity.iloc[-1] - 10000,
                    atol=1e-6,
                )
                series.append(r.equity.resample("1D").last())
            pd.concat(series, axis=1, keys=symbols).to_csv(
                out / f"{k}_{part}_{legs.index(leg)}.csv"
            )
    print(leg, flush=True)


if __name__ == "__main__":
    assert dates[-1] == pd.Timestamp("2026-11-01", tz="UTC")
    with Pool(4) as pool:
        pool.map(folds, legs)
