from itertools import product

import numpy as np
import pandas as pd

from paths import output

root = output
syms = ["BTC", "ETH", "SOL"]
ref = pd.read_csv(root / "whole_curves.csv", index_col=0, parse_dates=[0]).C2
dates = ref.index
params = pd.DataFrame(
    product(
        [1, 2, 3, 4, 5],
        [0, 25, 50, 75, 100, 125],
        [1, 1.5, 2, 3],
        ["off", "mild", "strong"],
        [0, 4, 6, 8],
    ),
    columns=["risk", "vt", "lev", "ddrule", "cap"],
)


def events():
    timeline = pd.date_range(dates[0], dates[-1] + pd.Timedelta(hours=20), freq="4h")
    px = np.array(
        [
            pd.read_csv(root / (s + ".csv.gz"), index_col=0, parse_dates=[0])
            .close.resample("4h")
            .last()
            .loc[timeline]
            .values
            for s in syms
        ]
        * 2
    ).T
    tr = (
        pd.read_csv(root / "whole_trades.csv", parse_dates=["entry_time", "exit_time"])
        .query("strategy=='C2'")
        .copy()
    )
    tr = tr.sort_values(["entry_time", "symbol", "leg"])
    starts = {}
    end = {}
    ts = []
    for t in tr.itertuples():
        j = syms.index(t.symbol) + (3 if t.leg == "BB4" else 0)
        l = timeline.get_loc(t.entry_time)
        u = timeline.get_loc(t.exit_time) + (5 if j < 3 else 0)
        d = 1 if t.side == "long" else -1
        dist = (
            abs(px[l - 1, j] - t.entry_stop)
            if l
            else abs(
                pd.read_csv(root / (t.symbol + ".csv.gz"), index_col=0, parse_dates=[0])
                .loc[: timeline[0] - pd.Timedelta(hours=1)]
                .close.iloc[-1]
                - t.entry_stop
            )
        )
        starts.setdefault(l, []).append(
            (j, d, t.entry_px, dist, abs(t.entry_px - t.entry_stop), t.qty, t.vt)
        )
        end.setdefault(u, []).append((j, t.exit_px))
        ts.append((j, l, u, t.pnl / t.qty, t.symbol, t.leg, t.side))
    return timeline, px, starts, end, ts


def replay(p, stress=False):
    timeline, px, starts, end, ts = events()
    N = len(p)
    risk = p.risk.to_numpy() / 100
    vt = p.vt.to_numpy() / 100
    lev = p.lev.to_numpy()
    cap = np.where(p.cap > 0, p.cap / 100, 1e6)
    mild = p.ddrule.values == "mild"
    strong = p.ddrule.values == "strong"
    e = np.full((6, N), 10000.0)
    qty = np.zeros_like(e)
    reserve = np.zeros_like(e)
    active = np.zeros(6)
    mark = np.zeros(6)
    prev = e.copy()
    history = [[] for j in range(6)]
    daily = []
    orders = []
    turn = []
    peak = np.full(N, 10000.0)
    high = np.zeros(N)
    blocked = np.zeros(N)
    scaled = np.zeros(N)
    fee = 0.0005
    base = np.flatnonzero(
        (risk == 0.05) & (vt == 1.25) & (lev == 3) & ~mild & ~strong & (cap > 1)
    )[0]
    for i, dt in enumerate(timeline):
        if i % 6 == 0:
            bal = daily[-1] if daily else peak.copy()
            if i == 0 or dt.day == 1:
                f = np.repeat(
                    np.vstack((0.3 * bal / e[:3].sum(0), 0.7 * bal / e[3:].sum(0))),
                    3,
                    axis=0,
                )
            dd = 1 - bal / peak
            factor = np.where(
                mild,
                np.select(
                    [dd >= 0.15, dd >= 0.10, dd >= 0.05], [0.5, 0.7, 0.85], default=1.0
                ),
                np.where(
                    strong,
                    np.select(
                        [dd >= 0.15, dd >= 0.10, dd >= 0.05],
                        [0.25, 0.5, 0.75],
                        default=1.0,
                    ),
                    1.0,
                ),
            )
        if i in starts:
            book = (e * f).sum(0)
            requests = []
            for j, d, price, dist, actual, bq, bv in starts[i]:
                assert active[j] == 0
                scalar = np.ones(N)
                if len(history[j]) >= 20:
                    sigma = np.std(history[j][-20:], axis=0) * np.sqrt(
                        365 if j < 3 else 2190
                    )
                    scalar = np.where(
                        (vt > 0) & (sigma > 1e-12),
                        np.clip(vt / np.maximum(sigma, 1e-12), 0.25, 2.5),
                        1.0,
                    )
                fill = price * (1 + d * 0.001) / (1 + d * 0.0002) if stress else price
                amount = e[j] * np.minimum(risk * scalar / dist, lev / fill) * factor
                if not stress:
                    np.testing.assert_allclose(amount[base], bq, rtol=1e-7)
                requests.append((j, d, fill, amount, abs(fill - (price - d * actual))))
            # Reserve initial stop distance (without credit for trailing), same-side cap = 75% of total.
            used = reserve * f
            shares = {}
            for direction in set(v[1] for v in requests):
                need = sum(
                    f[j] * amount * a
                    for j, d, fill, amount, a in requests
                    if d == direction
                )
                available = 0.75 * cap * book - used[active == direction].sum(0)
                shares[direction] = np.clip(available / np.maximum(need, 1e-15), 0, 1)
            total = sum(
                f[j] * amount * a * shares[d] for j, d, fill, amount, a in requests
            )
            k = np.clip((cap * book - used.sum(0)) / np.maximum(total, 1e-15), 0, 1)
            for j, d, fill, amount, a in requests:
                ratio = k * shares[d]
                blocked += ratio == 0
                scaled += ratio < 1
                q = amount * ratio
                reserve[j] = q * a
                active[j] = d
                mark[j] = fill
                qty[j] = d * q
                orders.append(q * f[j])
                turn.append(q * f[j] * fill)
                e[j] -= fee * q * fill
            assert np.all(
                ((reserve * f).sum(0) <= np.maximum(used.sum(0), cap * book) + 1e-6)
            )
            high = np.maximum(high, (np.abs(qty) * mark[:, None] * f).sum(0) / book)
        for j, price in end.get(i, []):
            d = active[j]
            assert d != 0
            fill = price * (1 - d * 0.001) / (1 - d * 0.0002) if stress else price
            e[j] += qty[j] * (fill - mark[j]) - fee * abs(qty[j]) * fill
            active[j] = 0
            reserve[j] = 0
            qty[j] = 0
        for j in np.flatnonzero(active):
            e[j] += qty[j] * (px[i, j] - mark[j])
            mark[j] = px[i, j]
        for j in range(0 if i % 6 == 5 else 3, 6):
            if i >= 6 or j >= 3 and i > 0:
                history[j].append(e[j] / prev[j] - 1)
            if len(history[j]) > 20:
                history[j].pop(0)
            prev[j] = e[j]
        if i % 6 == 5:
            bal = (e * f).sum(0)
            daily.append(bal)
            peak = np.maximum(peak, bal)
            assert np.all(e > 0)
    a = np.array(daily)
    if not stress:
        np.testing.assert_allclose(a[:, base], ref, rtol=1e-7)
    assert not active.any()
    return a, np.array(orders), np.array(turn), high, blocked, scaled, ts


def measures(a):
    z = np.vstack([np.ones(a.shape[1]) * 10000, a])
    r = z[1:] / z[:-1] - 1
    dd = (z / np.maximum.accumulate(z, axis=0) - 1).min(0)
    ann = (z[-1] / 1e4) ** (365.25 / len(a)) - 1
    return pd.DataFrame(
        dict(
            total=z[-1] / 1e4 - 1,
            ann=ann,
            dd=dd,
            sharpe=r.mean(0) / r.std(0) * np.sqrt(365),
            calmar=ann / -dd,
            worst=r.min(0),
        )
    )


if __name__ == "__main__":
    a, q, t, g, b, s, ts = replay(params)
    df = pd.concat([params, measures(a)], axis=1)
    df["gross_at_entry"] = g
    df["blocked"] = b
    df["limited"] = s
    cut = np.searchsorted(dates, pd.Timestamp("2025-01-01", tz="UTC"))
    for n, x in [("fit", a[:cut]), ("later", a[cut:] / a[cut - 1] * 1e4)]:
        df = pd.concat([df, measures(x).add_prefix(n + "_")], axis=1)
    df.to_csv(root / "grid.csv")
    np.savez(root / "paths.npz", eq=a, q=q)
    for n, x in [
        ("fit", df[df.fit_dd >= -0.2].nlargest(3, "fit_ann")),
        ("full", df[df.dd >= -0.2].nlargest(4, "ann")),
        (
            "simple",
            df[(df.cap == 0) & (df.ddrule == "off") & (df.dd >= -0.2)].nlargest(
                4, "ann"
            ),
        ),
    ]:
        print(n, x.iloc[:, :10].round(4).to_string())
