from itertools import product

import numpy as np
import pandas as pd
from run import (
    BacktestEngine,
    CostModel,
    EmaPullbackV1,
    Pool,
    Signals,
    SizingConfig,
    StrategyParams,
    prepare,
)

from risk import dates, measures, params, root, syms


def back(arg):
    i, s, h, stress = arg
    b = (
        pd.read_csv(root / (s + ".csv.gz"), index_col=0, parse_dates=[0])
        .loc["2020-09-15":]
        .resample(f"{h}h")
        .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
        .reset_index()
    )
    st = EmaPullbackV1() if h == 24 else Signals(prepare(b, 30, 3.0, 1, 0))
    c = params.iloc[i]
    size = SizingConfig(
        risk_frac=c.risk / 100,
        vol_target=c.vt / 100,
        max_leverage=c.lev,
        bars_per_year=365 * 24 / h,
    )
    cost = CostModel(slippage=0.001, funding_per_8h=0.0001) if stress else CostModel()
    r = BacktestEngine(
        st,
        StrategyParams(dict(ema_n=15, slope_k=8, atr_mult=3.0 if h == 24 else 1.5)),
        size,
        cost,
        warmup=60 * 24 // h,
        allow_reversal=False,
        bar_ms=h * 3600000,
    ).run(b)
    return r.equity.resample("1D").last().values


if __name__ == "__main__":
    ids = [276, 564, 852, 1140, 1428, 804, 840, 612]
    args = list(product(ids, syms, [24, 4], [False, True]))
    with Pool(8) as pool:
        results = dict(zip(args, pool.map(back, args)))
    paths = np.load(root / "paths.npz")["eq"]
    curves = {}
    for i, stress in product(ids, [False, True]):
        legs = np.array(
            [np.mean([results[i, s, h, stress] for s in syms], axis=0) for h in [24, 4]]
        )
        a = np.zeros(len(dates))
        for l in range(len(a)):
            if not l or dates[l].day == 1:
                f = (
                    (a[l - 1] if l else 1e4)
                    * np.array([0.3, 0.7])
                    / (legs[:, l - 1] if l else 1e4)
                )
            a[l] = f @ legs[:, l]
        if not stress:
            np.testing.assert_allclose(a, paths[:, i], rtol=1e-7)
        else:
            curves[i] = a
    d = pd.DataFrame(curves, index=dates)
    d.to_csv(root / "stress_curves.csv")
    stats = measures(d.values)
    stats.index = ids
    stats.to_csv(root / "stress.csv")
    print(stats.round(4))
