import numpy as np
import pandas as pd
from research import out
from run import cols, grid, run
from score import blend, dates, ema, metric, weights

df = pd.read_csv(out / "results.csv")
assert np.isclose(df.query("part=='full' and name=='C'").annual.iloc[0], 0.40391955)
g = pd.read_csv(out / "grid.csv")
assert len(g) == 13440
x = g[g["squeeze"] == 1].reset_index(drop=True)
z = g[g["squeeze"] == 0].reset_index(drop=True)
assert x[cols[:-1] + ["ema"]].equals(z[cols[:-1] + ["ema"]])
for key in ["full_annual", "full_dd", "full_calmar"]:
    print(key, (x[key] > z[key]).sum())
rows = []
for part in ["full", "test", "stress"]:
    e = ema(part)
    idx = dates[-len(e) :]
    for i in [1776, 1777]:
        a, t = run(grid[i], part)
        for w in weights:
            curve = blend(e, a, w, idx)
            m = metric(curve)
            if part == "full":
                np.testing.assert_allclose(
                    g[(g.id == i) & (g.ema == w)].full_total, m["total"]
                )
            rows.append(dict(part=part, ema=w, squeeze=i % 2, **m))
f = pd.DataFrame(rows)
print(f[f.ema == 0.3])
f.to_csv(out / "sensitivity.csv", index=False)
for part in ["full", "walk", "test", "stress"]:
    q = pd.read_csv(out / (part + "_curves.csv"), index_col=0)
    for n in q.columns:
        np.testing.assert_allclose(
            q[n].iloc[-1] / 10000 - 1,
            df[(df.part == part) & (df.name == n)].total.iloc[0],
        )
