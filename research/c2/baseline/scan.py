"""Daily EMA grid. Run through pipeline.py baseline."""

from functools import lru_cache
from itertools import product
from multiprocessing import get_context

import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from app.strategies.ema_trend_v1 import EmaTrendV1

from paths import output

OUT = output
symbols = ["BTC", "ETH", "SOL"]
sources = ["btc", "ethusdt", "solusdt"]
strategies = {"pullback": EmaPullbackV1, "trend": EmaTrendV1}
keys = [
    "strategy",
    "ma_type",
    "ema_n",
    "slope_k",
    "atr_mult",
    "reanchor_min_bars",
    "vt",
]
grid = list(
    product(
        strategies,
        ["ema", "sma", "wma", "dema", "tema"],
        [10, 15, 20, 30],
        [3, 5, 8, 10],
        [2, 3, 4],
        [1, 3],
        [0.25, 0.75, 1.25],
    )
)


def read(name):
    d = pd.read_csv(
        "../docs/research/data/" + name + "_1h.csv", parse_dates=["open_time"]
    ).set_index("open_time")
    assert d.index.is_unique and d.index.is_monotonic_increasing
    day = d.resample("1D")
    a = day.agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
    a = a[day.close.count() == 24].reset_index()
    assert a.open_time.equals(
        pd.Series(pd.date_range("2023-01-01", "2026-10-31", tz="UTC"))
    )
    return a


data = [read(s) for s in sources]
split = int((data[0].open_time < pd.Timestamp("2026-01-01", tz="UTC")).sum())


def window(i, part):
    return data[i].iloc[: split if part == "train" else None]


class RowCache:
    def __init__(self, d):
        self.iloc = list(d.itertuples(index=False))
        self.columns = d.columns
        self.open_time = d.open_time
        for k in ["close", "atr", "slope"]:
            col = type("Column", (), {})()
            col.iloc = d[k].to_numpy()
            setattr(self, k, col)

    def __getitem__(self, k):
        return getattr(self, k)

    def __len__(self):
        return len(self.iloc)


@lru_cache(12)
def cached(i, part, st, ma, n, k):
    cfg = StrategyParams(dict(ma_type=ma, ema_n=n, slope_k=k))
    return RowCache(strategies[st]().prepare(window(i, part), cfg))


def run(i, part, p, fast=False, cost=None):
    st, ma, n, k, m, b, vt = p
    s = strategies[st]()
    if fast:
        s.prepare = lambda d, c: cached(i, part, st, ma, n, k)
    cfg = StrategyParams(
        dict(
            ma_type=ma,
            ema_n=int(n),
            slope_k=int(k),
            atr_mult=float(m),
            reanchor_min_bars=int(b),
        )
    )
    e = BacktestEngine(
        s,
        cfg,
        SizingConfig(vol_target=float(vt)),
        cost or CostModel(),
        allow_reversal=False,
        warmup=split if part == "test" else 60,
        bar_ms=86400000,
    )
    return e.run(window(i, part))


def metrics(a):
    x = np.r_[10000.0, a]
    return [
        x[-1] / 10000 - 1,
        (max(x[-1], 0) / 10000) ** (365.25 / len(a)) - 1,
        (x / np.maximum.accumulate(x) - 1).min(),
    ]


def group(args):
    part, pp = args
    output = []
    for p in pp:
        rows = [run(i, part, p, True) for i in range(3)]
        curves = [r.equity.to_numpy() for r in rows]
        for sym, a, count in zip(
            symbols + ["Equal"],
            curves + [np.mean(curves, axis=0)],
            [len(r.trades) for r in rows] + [sum(len(r.trades) for r in rows)],
        ):
            output.append([sym, *p, *metrics(a), count])
    return output


def main():
    for i in range(3):
        for p in (grid[0], grid[1412], grid[-1]):
            r = run(i, "train", p)
            z = run(i, "train", p, True)
            np.testing.assert_allclose(r.equity, z.equity, rtol=1e-11)
    print("verified cache", flush=True)
    with get_context("fork").Pool(7) as pool:
        for part in ("train", "full"):
            rows = []
            for j, g in enumerate(
                pool.imap(
                    group, [(part, grid[i : i + 18]) for i in range(0, len(grid), 18)]
                )
            ):
                rows.extend(g)
                if j % 40 == 39:
                    print(part, j + 1, flush=True)
            frame = pd.DataFrame(
                rows, columns=["symbol", *keys, "total", "annual", "drawdown", "trades"]
            )
            frame.to_csv(OUT / (part + ".csv"), index=False)
            winners = frame.sort_values("total", ascending=False).drop_duplicates(
                "symbol"
            )
            winners.to_csv(OUT / (part + "_winners.csv"), index=False)
            print(winners.to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
