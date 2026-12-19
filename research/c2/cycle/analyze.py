from multiprocessing import Pool

import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig
from app.domain.strategy import StrategyParams
from app.services.backtest_engine import BacktestEngine, CostModel
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from research import out, symbols
from run import Signals, prepare

options = {
    "EMA": [("EMA", 1)],
    "C": [("EMA", 0.6), ("BB12", 0.4)],
    "C2": [("EMA", 0.3), ("BB4", 0.7)],
    "C3": [("EMA", 0.3), ("Sq4", 0.7)],
}


def back(arg):
    s, leg, left, start, end = arg
    h = {"EMA": 24, "BB12": 12, "BB4": 4, "Sq4": 4}[leg]
    a = pd.read_csv(out / (s + ".csv.gz"), index_col=0, parse_dates=[0])
    a = a.loc[(a.index >= left) & (a.index < end)]
    assert a.index.equals(pd.date_range(left, end, freq="h", inclusive="left")), (
        s,
        left,
        end,
    )
    b = (
        a.resample(f"{h}h")
        .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
        .reset_index()
    )
    p = StrategyParams(dict(ema_n=15, slope_k=8, atr_mult=1.5 if h == 4 else 3.0))
    st = (
        EmaPullbackV1()
        if h == 24
        else Signals(
            prepare(b, 20 if h == 12 else 30, 2 if h == 12 else 3, 1, leg == "Sq4")
        )
    )
    r = BacktestEngine(
        st,
        p,
        SizingConfig(vol_target=1.25, bars_per_year=365 * 24 / h),
        CostModel(),
        warmup=int((b.open_time < start).sum()),
        allow_reversal=False,
        bar_ms=h * 3600000,
    ).run(b)
    t = r.trades.copy()
    e = r.equity.resample("1D").last()
    inc = e.diff().fillna(e.iloc[0] - 10000)
    assert e.min() > 0
    assert abs(inc.sum() - (t.pnl.sum() if len(t) else 0)) < 1e-6
    detail = pd.DataFrame(0.0, index=e.index, columns=["long", "short", "gross"])
    for v in t.itertuples():
        l = v.entry_time.floor("D")
        u = v.exit_time.floor("D")
        mask = (b.open_time >= v.entry_time) & (b.open_time <= v.exit_time)
        px = b.loc[mask].set_index("open_time").close.resample("1D").last()
        pnl = (px - v.entry_px) * v.qty * (1 if v.side == "long" else -1) - v.entry_fee
        pnl.iloc[-1] = v.pnl
        detail.loc[l:u, v.side] += np.diff(np.r_[0, pnl])
        if l < u:
            detail.loc[l : u - pd.Timedelta(days=1), "gross"] += px.iloc[:-1] * v.qty
    np.testing.assert_allclose(detail.long + detail.short, inc, atol=1e-6)
    return e, detail, t.assign(symbol=s, leg=leg)


def metrics(eq, basis):
    v = np.r_[basis, eq]
    dd = v / np.maximum.accumulate(v) - 1
    low = int(np.argmin(dd))
    peak = int(np.argmax(v[: low + 1]))
    rec = np.flatnonzero(v[low:] >= v[peak])
    idx = eq.index.insert(0, eq.index[0] - pd.Timedelta(days=1))
    return dict(
        total=v[-1] / basis - 1,
        annual=(v[-1] / basis) ** (365.25 / len(eq)) - 1,
        dd=dd.min(),
        peak=idx[peak].date(),
        low=idx[low].date(),
        recovered=idx[low + rec[0]].date() if len(rec) else "open",
        recovery_days=rec[0] if len(rec) else None,
        underwater_days=(low + rec[0] if len(rec) else len(eq)) - peak,
    )


def study(label, syms, left, start, end):
    dates = [pd.Timestamp(x, tz="UTC") for x in (left, start, end)]
    jobs = [(s, l, *dates) for s in syms for l in ["EMA", "BB12", "BB4", "Sq4"]]
    with Pool(6) as pool:
        raw = {a[:2]: b for a, b in zip(jobs, pool.map(back, jobs))}
    idx = next(iter(raw.values()))[0].index
    rows = []
    trades = []
    curves = pd.DataFrame(index=idx)
    for key, legs in options.items():
        attrib = pd.DataFrame(0.0, index=idx, columns=["long", "short", "gross"] + syms)
        balance = 10000
        for _, m in pd.Series(idx, index=idx).groupby(idx.strftime("%Y-%m")):
            days = m.index
            l = idx.get_loc(days[0])
            for leg, w in legs:
                prev = sum(raw[s, leg][0].iloc[l - 1] if l else 10000 for s in syms)
                factor = balance * w / prev
                for s in syms:
                    e, d, t = raw[s, leg]
                    a = d.loc[days] * factor
                    attrib.loc[days, d.columns] += a
                    attrib.loc[days, s] += a.long + a.short
            balance += attrib.loc[days, syms].to_numpy().sum()
        eq = 10000 + attrib[syms].sum(axis=1).cumsum()
        curves[key] = eq
        np.testing.assert_allclose(eq, 10000 + (attrib.long + attrib.short).cumsum())
        attrib["gross_ratio"] = attrib.gross / eq
        attrib.to_csv(out / f"{label}_{key}_pnl.csv")
        t = pd.concat([raw[s, leg][2] for s in syms for leg, w in legs]).sort_values(
            ["exit_time", "symbol", "leg"]
        )
        trades.append(t.assign(strategy=key))
        for year in ["all"] + list(idx.year.unique()):
            x = eq if year == "all" else eq[idx.year == year]
            a = attrib.loc[x.index]
            u = t if year == "all" else t[t.exit_time.dt.year == year]
            neg = u.pnl < 0
            pos = idx.get_loc(x.index[0])
            rows.append(
                dict(
                    strategy=key,
                    year=year,
                    **metrics(x, eq.iloc[pos - 1] if pos else 10000),
                    trades=len(u),
                    loss_run=neg.groupby((~neg).cumsum()).sum().max(),
                    gross_peak=a.gross_ratio.max(),
                    worst_day=(a.long + a.short)
                    .div(eq.shift().fillna(10000).loc[x.index])
                    .min(),
                    **a[["long", "short"] + syms].sum().to_dict(),
                )
            )
    curves.to_csv(out / f"{label}_curves.csv")
    pd.concat(trades).to_csv(out / f"{label}_trades.csv", index=False)
    z = pd.DataFrame(rows)
    z.to_csv(out / f"{label}_summary.csv", index=False)
    print(label, z[z.year == "all"].round(4).to_string(index=False), flush=True)
    return curves


if __name__ == "__main__":
    c = study("base", symbols, "2023-01-01", "2023-03-02", "2026-11-01")
    ref = pd.read_csv(out.parent / "squeeze/full_detail.csv")
    np.testing.assert_allclose(
        c.values, ref[["EMA", "C", "PlainBest", "Matched"]].values, atol=1e-5
    )
