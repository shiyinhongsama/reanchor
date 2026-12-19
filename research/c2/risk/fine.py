import numpy as np
import pandas as pd

from risk import dates, measures, params, replay, root

p = params.loc[[1428] * 22].reset_index(drop=True)
p["risk"] = [5] + [j / 10 for j in range(20, 41)]
a = replay(p)[0]
v = measures(a)
v.insert(0, "risk", p.risk)
g = pd.read_csv(root / "grid.csv", index_col=0)
np.testing.assert_allclose(
    v.ann.iloc[[0, 1, 11, 21]], g.ann.loc[[1428, 564, 852, 1140]]
)
r = np.diff(np.log(np.vstack([np.full(len(p), 1e4), a])), axis=0).T.copy()
rng = np.random.default_rng(20261219)
dd = []
n = len(dates)
for j in range(100):
    k = (rng.integers(0, n, (100, (n + 29) // 30, 1)) + np.arange(30)) % n
    x = np.cumsum(r[:, k.reshape(100, -1)[:, :n]], axis=2)
    dd.append(
        -np.expm1((x - np.maximum(0, np.maximum.accumulate(x, axis=2))).min(axis=2))
    )
d = np.hstack(dd)
v["dd95"] = np.quantile(d, 0.95, axis=1)
v["over20"] = (d > 0.2).mean(axis=1)
v.to_csv(root / "fine.csv", index=False)
print(v[["risk", "ann", "dd", "dd95", "over20"]].round(4))
