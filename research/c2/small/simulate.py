"""Circular calendar-month block bootstrap of replayed daily portfolio returns."""
import numpy as np
import pandas as pd

SEED = 20261220


def simulate(hist, monthly, paths=10000, block=3, fade=0., gap=0., seed=SEED):
    # Only full months, keeping dates and all coin/strategy correlations together.
    hist = hist.loc[hist.index[0] if hist.index[0].day == 1 else
                    hist.index[0] + pd.offsets.MonthBegin():]
    if not hist.index[-1].is_month_end or not hist.index.equals(
            pd.date_range(hist.index[0], hist.index[-1], freq="D")):
        raise ValueError("Expected complete consecutive calendar months")
    if not 0 <= fade <= 1 or not 1 <= block <= 120:
        raise ValueError("Invalid scenario")
    logs = np.log1p(hist.ret)
    adj = logs - max(0., logs.mean()) * fade
    # For each month retain exact daily peak, trough and intra-month drawdown.
    stats = []
    for _, series in adj.groupby(adj.index.strftime("%Y-%m")):
        nav = np.exp(np.r_[0., series.cumsum().to_numpy()])
        stats.append([nav[-1], nav.max(), nav.min(), (nav/np.maximum.accumulate(nav)).min(),
                      hist.gross.loc[series.index[-1]]])
    factors, highs, lows, drops, gross = np.array(stats).T
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, len(stats), size=(paths, (119+block)//block))
    months = ((starts[:, :, None] + np.arange(block)) % len(stats)).reshape(paths, -1)[:, :120]
    # Adversarial stress, not an estimate of the frequency of a crash. Apply
    # one adverse move across all legs at the most exposed sampled month end.
    shock = gross[months].argmax(axis=1) if gap else None
    money = np.full(paths, 1000.)
    underwater = np.zeros(paths, dtype=int)
    longest = underwater.copy()
    ruin = np.zeros(paths, dtype=bool)
    nav = np.ones(paths)
    peak = nav.copy()
    month_peak = nav.copy()
    dd = np.zeros(paths)
    for t, idx in enumerate(months.T):
        active = ~ruin
        dd = np.maximum(dd, 1 - np.minimum(drops[idx], nav*lows[idx]/peak))
        peak = np.maximum(peak, nav*highs[idx])
        factor = factors[idx].copy()
        if gap:
            # Include a 0.5% maintenance margin proxy. After exhaustion, new
            # contributions remain in cash. No restart and no negative balances.
            remaining = 1 - gap*gross[idx]
            factor *= np.where(shock == t, np.where(remaining <= .005*gross[idx], 0, remaining), 1.)
        nav *= factor
        money = money * np.where(active, factor, 1.) + monthly
        ruin |= factor == 0
        dd = np.maximum(dd, 1 - nav/peak)
        month_peak = np.maximum(month_peak, nav)
        underwater = np.where(nav < month_peak*(1-1e-12), underwater+1, 0)
        longest = np.maximum(longest, underwater)
    return pd.DataFrame(dict(end=money, dd=dd, ruin=ruin, months_under=longest))


def summary(r, monthly):
    p5, p50, p95 = r.end.quantile([.05, .5, .95])
    return dict(monthly=monthly, paths=len(r), p5=p5, median=p50, p95=p95,
                below_paid=(r.end < 1000 + 120*monthly - 1e-6).mean(),
                dd50=r.dd.median(), dd95=r.dd.quantile(.95), exhausted=r.ruin.mean(),
                underwater50=r.months_under.median(), underwater95=r.months_under.quantile(.95),
                **{f"p{goal}k": (r.end >= goal*1000).mean() for goal in (100, 500, 1000, 10000)})
