import numpy as np
import pandas as pd
from app.domain.sizing import SizingConfig, position_size, vt_scalar
from scan import OUT, data, run, symbols

cfg = SizingConfig(vol_target=1.25)
p = ("pullback", "ema", 15, 8, 3, 1, 1.25)
rr = [run(i, "full", p) for i in range(3)]
eq = pd.concat([r.equity for r in rr], axis=1, keys=symbols)
eq["Equal"] = eq.mean(axis=1)
annual = []


def report(name, s, td, init):
    start = init
    fac = 1
    for y in [2023, 2024, 2025, 2026, "All"]:
        if y == "All":
            start = init
        a = s if y == "All" else s[s.index.year == y]
        t = td if y == "All" else td[td.exit_time.dt.year == y]
        x = np.r_[start, a.to_numpy()]
        ret = x[-1] / start - 1
        if y != "All":
            fac *= 1 + ret
        else:
            np.testing.assert_allclose(fac, 1 + ret)
        annual.append(
            [
                name,
                y,
                start,
                x[-1],
                x[-1] - start,
                100 * ret,
                100 * (x / np.maximum.accumulate(x) - 1).min(),
                len(t),
                100 * (t.pnl > 0).mean(),
                100 * ((1 + ret) ** (365.25 / len(a)) - 1) if y == "All" else None,
            ]
        )
        start = x[-1]


trades = pd.concat(
    [r.trades.assign(symbol=s) for s, r in zip(symbols, rr)], ignore_index=True
)
for s, r in zip(symbols, rr):
    report(s, eq[s], r.trades, 10000)
report("Equal", eq.Equal, trades, 10000)


# Reuse engine entry/exit schedule. Stops and signals are independent of size.
def replay(initial, shared):
    hist = np.zeros((len(eq) + 1, 3))
    hist[0] = 1000 if shared else 10000
    prices = [d.set_index("open_time").loc[eq.index] for d in data]
    alloc = {}
    rows = []
    for j, dt in enumerate(eq.index):
        account = initial + (hist[j] - hist[0]).sum()
        for i, (_, side, qty, fill) in alloc.items():
            account += (
                side * qty * (prices[i].open.iloc[j] - prices[i].close.iloc[j - 1])
            )
        assert account > 0
        for i, r in enumerate(rr):
            dv = r.equity.iloc[j] - (r.equity.iloc[j - 1] if j else 10000)
            hist[j + 1, i] = hist[j, i]
            if (i, dt) in entries:
                assert i not in alloc
                t = entries[i, dt]
                a = hist[max(1, j - 20) : j + 1, i]
                rets = [v / u - 1 for u, v in zip(a, a[1:]) if u > 0]
                scalar = vt_scalar(rets, cfg)
                side = 1 if t.side == "long" else -1
                dist = abs(prices[i].close.iloc[j - 1] - t.entry_stop)
                q = position_size(
                    account * 0.333 if shared else hist[j, i],
                    t.entry_px,
                    dist,
                    scalar,
                    cfg,
                )
                alloc[i] = (t, side, q, t.entry_px)
                rows.append(
                    [
                        symbols[i],
                        dt,
                        t.exit_time,
                        t.side,
                        t.entry_px,
                        t.exit_px,
                        q,
                        scalar,
                        t.pnl * q / t.qty,
                    ]
                )
            if i in alloc:
                t, side, q, fill = alloc[i]
                hist[j + 1, i] += dv * q / t.qty
                if t.exit_time == dt:
                    del alloc[i]
            else:
                assert abs(dv) < 1e-7
    assert not alloc
    if not shared:
        np.testing.assert_allclose(hist[1:], eq[symbols], rtol=1e-9)
    curve = initial + (hist[1:] - hist[0]).sum(axis=1)
    td = pd.DataFrame(
        rows,
        columns="symbol entry_time exit_time side entry_px exit_px qty vt pnl".split(),
    )
    np.testing.assert_allclose(curve[-1] - initial, td.pnl.sum())
    print(initial, "min ledger", hist.min(axis=0))
    if shared:
        name = "Shared" + str(initial)
        gains = pd.DataFrame(np.diff(hist, axis=0), index=eq.index, columns=symbols)
        byyear = gains.groupby(gains.index.year).sum()
        byyear.loc["Total"] = byyear.sum()
        byyear["Net"] = byyear.sum(axis=1)
        print(byyear.round(2))
        byyear.to_csv(OUT / (name + "_contribution.csv"))
        eq[name] = curve
        report(name, eq[name], td, initial)
        td.to_csv(OUT / (name + "_trades.csv"), index=False)


entries = {
    (i, t.entry_time): t for i, r in enumerate(rr) for t in r.trades.itertuples()
}
replay(30000, False)
for initial in [3000, 10000]:
    replay(initial, True)
table = pd.DataFrame(
    annual,
    columns="组合 年份 期初权益 期末权益 净利润 收益率% 最大回撤% 平仓笔数 胜率% 全期年化%".split(),
)
print(table.round(2).to_string(index=False))
table.to_csv(OUT / "annual.csv", index=False, encoding="utf-8-sig", float_format="%.6f")
eq.to_csv(OUT / "annual_equity.csv")
