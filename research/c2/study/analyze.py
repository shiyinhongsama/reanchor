import numpy as np
import pandas as pd
from research import names, out, periods

rows = []
series = {}
for tf in periods.values():
    for i, n in enumerate(names):
        for part in ["train", "test", "full", "stress"]:
            f = out / f"{tf}_{i}_{part}"
            e = pd.read_csv(str(f) + "_eq.csv", index_col=0, parse_dates=[0])
            t = pd.read_csv(str(f) + "_td.csv")
            for sym in e:
                a = e[sym]
                days = a.resample("1D").last()
                x = np.r_[10000, a.to_numpy()]
                d = np.r_[10000, days.to_numpy()]
                dr = np.diff(d) / d[:-1]
                ann = (x[-1] / 10000) ** (365.25 / len(days)) - 1
                dd = (x / np.maximum.accumulate(x) - 1).min()
                pnl = t.pnl / 3 if sym == "Equal" else t.loc[t.symbol == sym, "pnl"]
                np.testing.assert_allclose(pnl.sum(), x[-1] - 10000, atol=1e-6)
                y = days.groupby(days.index.year).last()
                yr = y / y.shift(fill_value=10000) - 1
                metrics = dict(
                    tf=tf,
                    strategy=n,
                    symbol=sym,
                    part=part,
                    total=x[-1] / 10000 - 1,
                    ann=ann,
                    dd=dd,
                    sharpe=dr.mean() / dr.std(ddof=1) * np.sqrt(365),
                    calmar=ann / abs(dd),
                    trades=len(pnl),
                    win=(pnl > 0).mean(),
                    payoff=pnl[pnl > 0].mean() / -pnl[pnl < 0].mean(),
                    **{str(k): v for k, v in yr.items()},
                )
                rows.append(metrics)
                if part in ["full", "test"]:
                    series[tf + "|" + n + "|" + sym + "|" + part] = days.round(
                        2
                    ).tolist()
df = pd.DataFrame(rows)
df.to_csv(out / "metrics.csv", index=False)
import json

(out / "curves.json").write_text(json.dumps(series))
a = df[df.symbol == "Equal"].pivot(
    index=["tf", "strategy"],
    columns="part",
    values=["ann", "total", "dd", "calmar", "sharpe", "trades"],
)
q = pd.DataFrame(
    dict(
        ann=a.ann.full,
        dd=a.dd.full,
        sr=a.sharpe.full,
        cal=a.calmar.full,
        train=a.calmar.train,
        test=a.total.test,
        testdd=a.dd.test,
        stress=a.ann.stress,
        trades=a.trades.full,
    )
)
print(q.sort_values("ann", ascending=False).round(3).to_string())
assert abs(q.loc[("1D", "EMA Pullback"), "ann"] - 0.381032) < 1e-6
