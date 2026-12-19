import numpy as np
import pandas as pd
from app.services.backtest_engine import CostModel
from scan import OUT, keys, metrics, run, symbols

out = []


def check(label, sym, p, part, row=None, cost=None):
    subset = symbols if sym == "Equal" else [sym]
    rr = [run(symbols.index(s), part, p, cost=cost) for s in subset]
    for s, r in zip(subset, rr):
        assert r.equity.min() > 0
        if len(r.trades):
            assert abs(r.trades.pnl.sum() - (r.equity.iloc[-1] - 1e4)) < 1e-6
            assert not (r.trades.entry_time == r.trades.exit_time.shift()).any()
        if label == "best":
            r.trades.to_csv(OUT / f"{sym}_{s}_trades.csv", index=False)
    a = np.mean([r.equity.to_numpy() for r in rr], axis=0)
    vals = [*metrics(a), sum(len(r.trades) for r in rr)]
    if row is not None:
        np.testing.assert_allclose(
            vals, [row.total, row.annual, row.drawdown, row.trades], atol=1e-10
        )
    if label == "best":
        pd.Series(a, index=rr[0].equity.index, name="equity").to_csv(
            OUT / f"{sym}_curve.csv"
        )
    out.append([label, sym, *p, *vals])


for part in ["train", "full"]:
    for _, row in pd.read_csv(OUT / (part + "_winners.csv")).iterrows():
        p = tuple(row[k] for k in keys)
        check("train" if part == "train" else "best", row.symbol, p, part, row)
        if part == "train":
            check("holdout", row.symbol, p, "test")
        else:
            check(
                "friction",
                row.symbol,
                p,
                "full",
                cost=CostModel(slippage=0.001, funding_per_8h=0.0001),
            )
for sym in ["ETH", "Equal"]:
    for part in ["full", "test"]:
        check("baseline_" + part, sym, ("pullback", "ema", 15, 8, 3, 1, 1.25), part)
df = pd.DataFrame(
    out, columns=["label", "symbol", *keys, "total", "annual", "drawdown", "trades"]
)
df.to_csv(OUT / "verified.csv", index=False)
print(
    df[["label", "symbol", "total", "annual", "drawdown", "trades"]].to_string(
        index=False
    )
)
