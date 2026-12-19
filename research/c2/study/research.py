import hashlib
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from app.strategies.ema_trend_v1 import EmaTrendV1

from paths import output

out = output
symbols = ["BTC", "ETH", "SOL"]
names = [
    "EMA Pullback",
    "EMA Trend",
    "Donchian",
    "SuperTrend",
    "KAMA",
    "Dual SMA",
    "Bollinger",
    "TSMOM",
]
periods = {24: "1D", 12: "12H", 4: "4H"}
inputs = [
    Path("../docs/research/data/" + f + "_1h.csv")
    for f in ("btc", "ethusdt", "solusdt")
]


def read(f, h):
    a = pd.read_csv(f, parse_dates=["open_time"]).set_index("open_time")
    assert a.index.equals(
        pd.date_range("2023-01-01", "2026-10-31 23:00", freq="h", tz="UTC")
    )
    assert (
        a.notna().all().all()
        and (a.low > 0).all()
        and (a.high >= a[["open", "close", "low"]].max(axis=1)).all()
        and (a.low <= a[["open", "close"]].min(axis=1)).all()
    )
    return (
        a.resample(str(h) + "h")
        .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
        .reset_index()
    )


class Rule:
    def __init__(self, i):
        self.i = i

    def prepare(self, b, p):
        d = EmaPullbackV1().prepare(b, p)
        c = d.close
        if self.i == 2:
            d["go"] = (c > d.high.shift().rolling(20).max()).astype(int) - (
                c < d.low.shift().rolling(20).min()
            ).astype(int)
            d["leave"] = (c > d.high.shift().rolling(10).max()).astype(int) - (
                c < d.low.shift().rolling(10).min()
            ).astype(int)
            return d
        if self.i == 6:
            mid = c.rolling(20).mean()
            v = c.rolling(20).std(ddof=0)
            d["go"] = (c > mid + 2 * v).astype(int) - (c < mid - 2 * v).astype(int)
            d["leave"] = np.sign(c - mid)
            return d
        if self.i == 3:
            mid = (d.high + d.low) / 2
            a = EmaPullbackV1().prepare(b, StrategyParams(dict(atr_n=10))).atr
            u, l = (mid + 3 * a).to_numpy(copy=True), (mid - 3 * a).to_numpy(copy=True)
            x = c.to_numpy()
            sign = np.ones(len(c))
            for j in range(1, len(x)):
                if x[j - 1] <= u[j - 1]:
                    u[j] = min(u[j], u[j - 1])
                if x[j - 1] >= l[j - 1]:
                    l[j] = max(l[j], l[j - 1])
                sign[j] = (
                    (1 if x[j] > u[j] else -1)
                    if sign[j - 1] < 0
                    else (-1 if x[j] < l[j] else 1)
                )
            z = pd.Series(sign, index=c.index)
        if self.i == 4:
            er = (c.diff(10).abs() / c.diff().abs().rolling(10).sum()).fillna(0)
            alpha = (er * (2 / 3 - 2 / 31) + 2 / 31) ** 2
            k = c.to_numpy(copy=True)
            k[9] = c.iloc[:10].mean()
            for j in range(10, len(k)):
                k[j] = k[j - 1] + alpha.iloc[j] * (k[j] - k[j - 1])
            z = pd.Series(k, index=c.index).diff(5)
        if self.i == 5:
            z = c.rolling(10).mean() - c.rolling(50).mean()
        if self.i == 7:
            z = c.diff(30)
        d["go"] = ((z > 0) & (z.shift() <= 0)).astype(int) - (
            (z < 0) & (z.shift() >= 0)
        ).astype(int)
        d["leave"] = np.sign(z)
        return d

    def entry_signal(self, b, t, p):
        return int(b.go.iloc[t - 1])

    def exit_signal(self, b, t, side, p):
        return side * b.leave.iloc[t - 1] < 0


def job(arg):
    h, i = arg
    m = 24 // h
    name = names[i]
    tf = periods[h]
    s = EmaPullbackV1() if i == 0 else EmaTrendV1() if i == 1 else Rule(i)
    p = StrategyParams(
        dict(
            ema_n=20 if i == 1 else 15,
            slope_k=5 if i == 1 else 8,
            atr_n=14,
            atr_mult=3.0,
            reanchor_min_bars=1,
        )
    )
    bars = [read(f, h) for f in inputs]
    split = 1096 * m
    for b in bars:
        pd.testing.assert_frame_equal(
            s.prepare(b, p).iloc[:split], s.prepare(b.iloc[:split], p)
        )
    for part in ["train", "test", "full", "stress"]:
        curves = []
        ts = []
        for sym, b in zip(symbols, bars):
            cost = (
                CostModel(slippage=0.001, funding_per_8h=0.0001)
                if part == "stress"
                else CostModel()
            )
            e = BacktestEngine(
                s,
                p,
                SizingConfig(vol_target=1.25, bars_per_year=365 * m),
                cost,
                warmup=split if part == "test" else 60 * m,
                allow_reversal=False,
                bar_ms=h * 3600000,
            )
            r = e.run(b.iloc[:split] if part == "train" else b)
            t = r.trades.copy()
            assert len(t) and not (t.entry_time == t.exit_time.shift()).any()
            np.testing.assert_allclose(
                t.pnl.sum(), r.equity.iloc[-1] - 10000, atol=1e-6
            )
            assert r.equity.min() > 0
            curves.append(r.equity)
            ts.append(t.assign(symbol=sym))
        eq = pd.concat(curves, axis=1, keys=symbols)
        eq["Equal"] = eq.mean(axis=1)
        td = pd.concat(ts, ignore_index=True)
        prefix = out / f"{tf}_{i}_{part}"
        eq.to_csv(str(prefix) + "_eq.csv")
        td.to_csv(str(prefix) + "_td.csv", index=False)
    print(tf, name, flush=True)


if __name__ == "__main__":
    (out / "inputs.txt").write_text(
        "".join(
            hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name + "\n"
            for f in inputs
        )
    )
    with Pool(7) as pool:
        pool.map(job, [(h, i) for h in periods for i in range(8)], chunksize=1)
