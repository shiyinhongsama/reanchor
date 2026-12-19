from itertools import product

import numpy as np
import pandas as pd
from folds import dates, legs
from research import out, periods, symbols

labels = ["EMA", "SMA", "BB", "DC"]


def load(part, k=None):
    a = []
    for j, (h, i) in enumerate(legs):
        f = out / (
            f"{periods[h]}_{i}_{part}_eq.csv" if k is None else f"{k}_{part}_{j}.csv"
        )
        x = pd.read_csv(f, index_col=0, parse_dates=[0])[symbols].resample("1D").last()
        a.append(x.mean(axis=1) / 10000)
    v = pd.concat(a, axis=1, keys=labels)
    assert (v > 0).all().all() and v.index.is_unique
    return v


def perf(x):
    z = np.vstack([np.ones(x.shape[1]), x])
    r = z[1:] / z[:-1] - 1
    ann = z[-1] ** (365.25 / len(x)) - 1
    dd = (z / np.maximum.accumulate(z, axis=0) - 1).min(axis=0)
    return pd.DataFrame(
        dict(
            total=z[-1] - 1,
            annual=ann,
            dd=dd,
            calmar=ann / -dd,
            sharpe=r.mean(axis=0) / r.std(axis=0, ddof=1) * np.sqrt(365),
        )
    )


W = (
    np.array(
        [
            (a, b, c, 20 - a - b - c)
            for a, b, c in product(range(21), repeat=3)
            if a >= 8 and a + b + c <= 20
        ]
    )
    / 20
)
assert len(W) == 455


def grid(x):
    return perf(x.values @ W.T)


def best(x):
    return W[grid(x).calmar.idxmax()]


v = load("full")
r = v.pct_change()
r.iloc[0] = v.iloc[0] - 1
print(r.corr().round(3))
r.corr().to_csv(out / "correlation.csv")


def weights(w):
    return "-".join(str(round(a * 100)) for a in w)


fixed = {
    "EMA": [1, 0, 0, 0],
    "Equal": [0.25] * 4,
    "EMA+SMA": [0.6, 0.4, 0, 0],
    "EMA+BB": [0.6, 0, 0.4, 0],
    "EMA+DC": [0.6, 0, 0, 0.4],
    "Core": [0.55, 0.15, 0.15, 0.15],
}
train = load("train")
tr = best(train)
fw = best(v)
fixed["Light"] = [0.95, 0, 0.05, 0]
fixed["TrainBest"] = tr
fixed["FullBest"] = fw
print("train", tr, "full", fw, "max annual", W[grid(v).annual.idxmax()])
stats = []


def save(x, part):
    y = perf(x.values)
    y.index = x.columns
    y["part"] = part
    yr = x.groupby(x.index.year).last()
    for year, line in (yr / yr.shift(fill_value=1) - 1).iterrows():
        y[str(year)] = line
    stats.append(y)
    (10000 * x).round(4).to_csv(out / (part + "_curves.csv"))
    print(part, y[["total", "annual", "dd", "calmar", "sharpe"]].round(4).to_string())


scan = pd.DataFrame(W, columns=labels)
for part in ["train", "test", "full", "stress"]:
    x = load(part)
    scan = pd.concat([scan, grid(x).add_prefix(part + "_")], axis=1)
    save(pd.DataFrame({n: x.values @ w for n, w in fixed.items()}, index=x.index), part)
scan.to_csv(out / "grid.csv", index=False)
pd.DataFrame(fixed, index=labels).T.to_csv(out / "weights.csv")
walk = []
seq = []
alt = []
for k, (left, right) in enumerate(zip(dates, dates[1:])):
    fit = load("fit", k)
    assert fit.index[-1] < left
    w = best(fit)
    d = {n: a for n, a in fixed.items() if n not in ["TrainBest", "FullBest"]}
    d["Rolling"] = w
    for part, res in [("oos", seq), ("cost", alt)]:
        x = load(part, k)
        assert x.index[0] == left and x.index[-1] + pd.Timedelta(days=1) == right
        c = pd.DataFrame({n: x.values @ a for n, a in d.items()}, index=x.index)
        if part == "oos":
            walk.append(
                dict(
                    start=left.date(),
                    end=x.index[-1].date(),
                    weights=weights(w),
                    **(c.iloc[-1] - 1).to_dict(),
                )
            )
        res.append(c if not res else c * res[-1].iloc[-1])
for part, a in [("walk", seq), ("walkstress", alt)]:
    x = pd.concat(a)
    assert x.index.equals(pd.date_range(dates[0], dates[-1], inclusive="left"))
    save(x, part)
wf = pd.DataFrame(walk)
print(wf.round(3).to_string(index=False))
print((wf.iloc[:, 3:].gt(wf.EMA, axis=0)).sum())
wf.to_csv(out / "fold_returns.csv", index=False)
pd.concat(stats).rename_axis("name").to_csv(out / "results.csv")
# Continuous sleeves. Scale capital at UTC boundaries, no liquidation or reset of VT.
parts = [load(p) for p in ("full", "stress")]


def segment(a, l, h):
    return a.loc[(a.index >= l) & (a.index < h)] / a.loc[l - pd.Timedelta(days=1)]


paths = [[], [], [], []]
history = []
for k, (l, h) in enumerate(zip(dates, dates[1:])):
    w = best(segment(v, l - pd.DateOffset(years=1), l))
    d["Rolling"] = w
    d["ReplayWeights"] = np.array(list(map(int, walk[k]["weights"].split("-")))) / 100
    d["Pair45"] = [0.45, 0.55, 0, 0]
    history.append([l, h, *w])
    for j, a in enumerate(parts):
        z = segment(a, l, h)
        for stress in [False, True]:
            arr = paths[2 * j + int(stress)]
            values = pd.DataFrame(
                {n: z.values @ b for n, b in d.items()}, index=z.index
            )
            if stress:
                values *= 0.999
            arr.append(values if not arr else values * arr[-1].iloc[-1])
pd.DataFrame(history, columns=["from", "until", *labels]).to_csv(
    out / "continuous_weights.csv", index=False
)
for name, arr in zip(
    ["continuous", "continuous_haircut", "highcost", "highcost_haircut"], paths
):
    y = pd.concat(arr)
    if name == "continuous":
        np.testing.assert_allclose(y.EMA, segment(v, dates[0], dates[-1]).EMA)
        print(
            "excess",
            [
                (
                    n,
                    sum(
                        a.iloc[-1][n] / (prev.iloc[-1][n] if prev is not None else 1)
                        > a.EMA.iloc[-1]
                        / (prev.EMA.iloc[-1] if prev is not None else 1)
                        + 1e-10
                        for a, prev in zip(arr, [None] + arr)
                    ),
                )
                for n in d
            ],
        )
        z = pd.DataFrame([a.iloc[-1] for a in arr])
        (z / z.shift(fill_value=1) - 1).to_csv(out / "continuous_returns.csv")
    save(y, name)
pd.concat(stats).rename_axis("name").to_csv(out / "results.csv")
print(
    scan.loc[
        (scan.BB == 0) & (scan.DC == 0),
        ["EMA", "full_annual", "full_dd", "full_calmar"],
    ].round(4)
)
# Extend quarterly schedule back to start. Isolate date selection vs rebalance.
for part in ["full", "stress"]:
    x = load(part)
    for label, freq in [("quarter", 3), ("month", 1)]:
        paths = []
        a = x.values
        groups = (x.index.year * 12 + x.index.month - 5) // freq
        for _, slice_ in x.groupby(groups):
            prev = x.index.get_loc(slice_.index[0]) - 1
            z = slice_ if prev < 0 else slice_ / x.iloc[prev]
            y = pd.DataFrame({n: z.values @ w for n, w in fixed.items()}, index=z.index)
            paths.append(y if not paths else y * paths[-1].iloc[-1])
        c = pd.concat(paths)
        np.testing.assert_allclose(c.EMA, x.EMA)
        save(c, label + "_" + part)
pd.concat(stats).rename_axis("name").to_csv(out / "results.csv")
print(
    "dominant",
    (
        (scan.full_annual > scan.full_annual.iloc[-1] + 1e-9)
        & (scan.full_dd > scan.full_dd.iloc[-1] + 1e-9)
    ).sum(),
)
