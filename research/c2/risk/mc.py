import numpy as np
import pandas as pd

from risk import dates, root

ids = [564, 852, 1140, 1428, 854, 856, 804, 840]
paths = np.load(root / "paths.npz")["eq"][:, ids]
df = pd.DataFrame(paths, index=dates, columns=ids)
df.to_csv(root / "curves.csv")
y = df.groupby(dates.year).last()
(y / y.shift(fill_value=1e4) - 1).to_csv(root / "annual.csv")
r = np.diff(np.log(np.vstack([np.full(len(ids), 1e4), paths])), axis=0).T.copy()
N = 10000
rng = np.random.default_rng(20261219)
rows = []
for block in [30, 10, 90]:
    n = len(dates)
    dd = []
    ann = []
    for j in range(N // 100):
        k = (
            rng.integers(0, n, (100, (n + block - 1) // block, 1)) + np.arange(block)
        ) % n
        k = k.reshape(100, -1)[:, :n]
        x = np.cumsum(r[:, k], axis=2)
        ann.append(np.expm1(x[:, :, -1] * (365.25 / n)))
        dd.append(
            -np.expm1((x - np.maximum(0, np.maximum.accumulate(x, axis=2))).min(axis=2))
        )
    for i, (a, d) in enumerate(zip(np.hstack(ann), np.hstack(dd))):
        rows.append(
            dict(
                id=ids[i],
                days=block,
                annual05=np.quantile(a, 0.05),
                median_ann=np.median(a),
                median_dd=np.median(d),
                dd95=np.quantile(d, 0.95),
                over20=(d > 0.2).mean(),
                over30=(d > 0.3).mean(),
                loss=(a < 0).mean(),
            )
        )
mc = pd.DataFrame(rows)
mc.to_csv(root / "mc.csv", index=False)
print(mc[mc.days == 30].round(4).to_string(index=False))
tr = (
    pd.read_csv(root / "whole_trades.csv")
    .query("strategy=='C2'")
    .sort_values(["exit_time", "symbol", "leg"])
)
neg = tr.pnl.values < 0
runs = []
for block in [5, 10, 20]:
    m = len(neg)
    k = (rng.integers(0, m, (N, (m + block - 1) // block, 1)) + np.arange(block)) % m
    state = np.zeros(N)
    best = np.zeros(N)
    for loss in neg[k.reshape(N, -1)[:, :m]].T:
        state = (state + 1) * loss
        best = np.maximum(state, best)
    runs.append(
        dict(
            block=block,
            median=np.median(best),
            p95=np.quantile(best, 0.95),
            ge15=(best >= 15).mean(),
        )
    )
print(runs)
pd.DataFrame(runs).to_csv(root / "streak.csv", index=False)
