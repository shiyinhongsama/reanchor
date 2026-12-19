import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from research import out
from run import bars, cols, grid, run

dates = pd.date_range("2023-03-02", "2026-10-31", tz="UTC")
cut = dates.searchsorted(pd.Timestamp("2026-01-01", tz="UTC"))
weights = np.arange(3, 10) / 10


def ema(part):
    e = []
    for i in range(3):
        b = bars(24, i)
        if part == "train":
            b = b.iloc[:1096]
        cost = (
            CostModel(slippage=0.001, funding_per_8h=0.0001)
            if part == "stress"
            else CostModel()
        )
        z = BacktestEngine(
            EmaPullbackV1(),
            StrategyParams(dict(ema_n=15, slope_k=8)),
            SizingConfig(vol_target=1.25),
            cost,
            warmup=1096 if part == "test" else 60,
            bar_ms=86400000,
            allow_reversal=False,
        ).run(b)
        e.append(z.equity.to_numpy())
    return np.mean(e, axis=0)


def blend(e, b, w, idx):
    start = np.flatnonzero(np.r_[True, np.diff(idx.month) != 0])
    x = np.empty_like(b, dtype=float)
    for j, k in zip(start, np.r_[start[1:], len(idx)]):
        x[..., j:k] = (x[..., j - 1 : j] if j else 1) * (
            w * e[j:k] / (e[j - 1] if j else 10000)
            + (1 - w) * b[..., j:k] / (b[..., j - 1 : j] if j else 10000)
        )
    return x


def metric(a):
    z = np.concatenate([np.ones((*a.shape[:-1], 1)), a], axis=-1)
    dd = (z / np.maximum.accumulate(z, axis=-1) - 1).min(axis=-1)
    ann = a[..., -1] ** (365.25 / a.shape[-1]) - 1
    return dict(total=a[..., -1] - 1, annual=ann, dd=dd, calmar=ann / -dd)


def seg(a, l, r):
    return a[..., l:r] / (a[..., l - 1 : l] if l else 1)


if __name__ == "__main__":
    data = np.load(out / "cache.npz")
    B = data["eq"]
    counts = data["counts"]
    E = ema("full")
    assert B.min() > 0
    folds = list(
        zip(
            *[
                pd.date_range("2024-05-01", periods=11, freq="3MS", tz="UTC")[
                    j : 10 + j
                ]
                for j in [0, 1]
            ]
        )
    )
    chunks = []
    for w in weights:
        a = blend(E, B, w, dates)
        f = pd.DataFrame(grid, columns=cols)
        f["ema"] = w
        f["id"] = f.index
        f["trades"] = counts[:, 0]
        f["losses"] = counts[:, 1]
        for part, x in [
            ("fit", a[:, :cut]),
            ("later", seg(a, cut, len(dates))),
            ("full", a),
        ]:
            for n, v in metric(x).items():
                f[part + "_" + n] = v
        for j, (l, r) in enumerate(folds):
            x, y, z = dates.searchsorted([l - pd.DateOffset(years=1), l, r])
            f["score" + str(j)] = metric(seg(a, x, y))["calmar"]
        chunks.append(f)
    df = pd.concat(chunks, ignore_index=True)
    df.to_csv(out / "grid.csv", index=False)
    names = {"EMA": (0, 1.0), "C": (0, 0.6), "Squeeze": (1, 0.6)}

    def pick(sq, key):
        z = df[df["squeeze"] == sq]
        row = z.loc[z[key].idxmax()]
        return int(row.id), float(row.ema)

    for sq, n in enumerate(["PlainBest", "TightBest"]):
        names[n] = pick(sq, "fit_calmar")
    rows = []
    tds = []
    for part in ["full", "test", "stress"]:
        e = ema(part)
        idx = dates[-len(e) :]
        curves = {}
        for name, (i, w) in names.items():
            b, t = run(grid[i], part)
            if part == "full":
                np.testing.assert_allclose(b, B[i])
            a = blend(e, b, w, idx)
            curves[name] = a * 10000
            if w != 1 and len(t):
                tds.append(t.assign(part=part, rule=name))
            yy = pd.Series(a, index=idx).groupby(idx.year).last()
            rows.append(
                dict(
                    part=part,
                    name=name,
                    **metric(a),
                    **{str(k): v for k, v in (yy / yy.shift(fill_value=1) - 1).items()},
                )
            )
        pd.DataFrame(curves, index=idx).to_csv(out / (part + "_curves.csv"))
    td = pd.concat(tds, ignore_index=True)
    td.to_csv(out / "bb_trades.csv", index=False)
    print("picked", [(k, grid[i], w) for k, (i, w) in names.items()])
    print(td[td.part == "full"].groupby("rule").pnl.agg(["size", "sum"]))
    print(
        td[(td.part == "full") & (td.pnl < 0) & (td.bars <= 3)].groupby("rule").size()
    )
    print("matched pairs")
    q = df[df["squeeze"] == 1].reset_index(drop=True)
    p = df[df["squeeze"] == 0].reset_index(drop=True)
    for k in ["full_annual", "full_dd", "full_calmar", "later_total", "fit_calmar"]:
        print(k, (q[k] > p[k]).mean(), (q[k] - p[k]).median())
    pd.DataFrame(
        [
            dict(name=n, id=i, ema=w, **dict(zip(cols, grid[i])))
            for n, (i, w) in names.items()
        ]
    ).to_csv(out / "chosen.csv", index=False)
    records = []
    paths = []
    for j, (l, r) in enumerate(folds):
        y, z = dates.searchsorted([l, r])
        signals = {
            "EMA": (0, 1.0),
            "C": (0, 0.6),
            "Squeeze": (1, 0.6),
            "RollPlain": pick(0, "score" + str(j)),
            "RollTight": pick(1, "score" + str(j)),
        }
        d = {}
        for name, (i, w) in signals.items():
            a = seg(blend(E, B[i], w, dates), y, z)
            records.append(
                dict(
                    name=name,
                    start=l.date(),
                    until=r.date(),
                    ema=w,
                    **dict(zip(cols, grid[i])),
                    **metric(a),
                )
            )
            d[name] = a * (paths[-1][name].iloc[-1] if paths else 1)
        paths.append(pd.DataFrame(d, index=dates[y:z]))
    pd.DataFrame(records).to_csv(out / "folds.csv", index=False)
    path = pd.concat(paths)
    assert path.index.equals(dates[dates >= folds[0][0]])
    (path * 10000).to_csv(out / "walk_curves.csv")
    for n in path:
        rows.append(dict(part="walk", name=n, **metric(path[n].values)))
    stats = pd.DataFrame(rows)
    stats.to_csv(out / "results.csv", index=False)
    print(stats.round(4).to_string(index=False))
