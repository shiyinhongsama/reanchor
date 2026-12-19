from functools import lru_cache
from itertools import product
from multiprocessing import Pool
from types import SimpleNamespace

import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from research import inputs, out, read, symbols

grid = list(
    product(
        [12, 24, 8, 4],
        [20, 10, 30, 60],
        [2.0, 1.5, 2.5, 3.0],
        [3.0, 1.5, 2.0, 4.0, 5.0],
        [1, 2, 3],
        [0, 1],
    )
)
cols = ["hours", "window", "sigma", "atr", "confirm", "squeeze"]


@lru_cache(None)
def bars(h, i):
    return read(inputs[i], h)


class Cache:
    def __init__(self, d):
        self.iloc = list(d.itertuples(index=False))
        self.open_time = d.open_time
        for c in ["close", "atr"]:
            setattr(self, c, SimpleNamespace(iloc=d[c].to_numpy()))

    def __len__(self):
        return len(self.iloc)

    def __getitem__(self, k):
        return getattr(self, k)


class Signals:
    def __init__(self, cached):
        self.data = cached

    def prepare(self, b, p):
        return self.data

    def entry_signal(self, d, t, p):
        return int(d.iloc[t - 1].go)

    def exit_signal(self, d, t, side, p):
        return side * d.iloc[t - 1].leave < 0


def prepare(b, n, k, q, sq):
    d = EmaPullbackV1().prepare(b, StrategyParams({}))
    c = d.close
    mid = c.rolling(n).mean()
    sd = c.rolling(n).std(ddof=0)
    long = (c > mid + k * sd).rolling(q).sum() == q
    short = (c < mid - k * sd).rolling(q).sum() == q
    d["go"] = long.astype(int) - short.astype(int)
    if sq:
        width = sd / mid
        tight = width <= width.rolling(60, min_periods=30).quantile(0.2)
        ready = tight.shift(q).rolling(10).max() == 1
        d["go"] = d.go.where(ready, 0)
    d["leave"] = np.sign(c - mid)
    return d


@lru_cache(24)
def pre(h, i, n, k, q, sq):
    return Cache(prepare(bars(h, i), n, k, q, sq))


def run(p, part="full", fast=False):
    h, n, k, m, q, sq = p
    r = 24 // h
    eq = []
    ts = []
    for i in range(3):
        b = bars(h, i)
        if part == "train":
            b = b.iloc[: 1096 * r]
        if fast:
            assert part == "full"
            s = Signals(pre(h, i, n, k, q, sq))
        else:
            d = prepare(b, n, k, q, sq)
            if part == "full":
                pd.testing.assert_frame_equal(
                    d.iloc[: 1096 * r], prepare(b.iloc[: 1096 * r], n, k, q, sq)
                )
            s = Signals(d)
        cost = (
            CostModel(slippage=0.001, funding_per_8h=0.0001)
            if part == "stress"
            else CostModel()
        )
        res = BacktestEngine(
            s,
            StrategyParams(dict(atr_mult=m)),
            SizingConfig(vol_target=1.25, bars_per_year=365 * r),
            cost,
            warmup=(1096 if part == "test" else 60) * r,
            bar_ms=h * 3600000,
            allow_reversal=False,
        ).run(b)
        t = res.trades
        if len(t):
            assert not (t.entry_time == t.exit_time.shift()).any()
            ts.append(
                t.assign(
                    symbol=symbols[i],
                    bars=(t.exit_time - t.entry_time) / pd.Timedelta(hours=h) + 1,
                )
            )
        assert (
            abs((t.pnl.sum() if len(t) else 0) - (res.equity.iloc[-1] - 10000)) < 1e-6
        )
        eq.append(res.equity.to_numpy().reshape(-1, r)[:, -1])
    return np.mean(eq, axis=0), pd.concat(
        ts, ignore_index=True
    ) if ts else pd.DataFrame()


def task(j):
    a, t = run(grid[j], fast=True)
    return a, len(t), int((t.pnl < 0).sum()) if len(t) else 0


if __name__ == "__main__":
    for j in [0, 1, 122, 910, 1919]:
        np.testing.assert_allclose(run(grid[j])[0], task(j)[0])
    with Pool(9) as pool:
        rows = []
        for t in pool.imap(task, range(len(grid)), chunksize=10):
            rows.append(t)
            if len(rows) % 200 == 0:
                print(len(rows), flush=True)
    np.savez(
        out / "cache.npz",
        eq=np.array([a for a, b, c in rows]),
        counts=np.array([[b, c] for a, b, c in rows]),
    )
