"""Replay the six C2 legs, then run paired stress scenarios."""
import hashlib

import numpy as np
import pandas as pd

from funding import ARCHIVES, ROOT
from replay import SPECS, inputs, replay, signals
from simulate import simulate, summary


def main():
    feeds = {s: inputs(s) for s in SPECS}
    data = [(s, h, hours, signals(bars, h)) for h in (24, 4)
            for s, (bars, hours) in feeds.items()]
    history, outcomes = [], []
    for monthly in (500, 750, 1000):
        for name, options in [("base", {}), ("continuous", dict(fractional=True)),
                              ("risk3", dict(risk=.03)), ("slip10", dict(slip=.001)),
                              ("funding", dict(funding_shock=True)), ("recent", dict(recent=True))]:
            frame, trades = replay(data, monthly, **options)
            if not np.isfinite(frame.values).all() or not (frame.nav > 0).all():
                raise ValueError("Invalid historical valuation")
            frame.to_csv(ROOT / f"{name}-{monthly}.csv")
            trades.to_csv(ROOT / f"orders-{name}-{monthly}.csv", index=False)
            final = frame.iloc[-1]
            dd = 1 - frame.nav / frame.nav.cummax().clip(lower=1)
            row = dict(case=name, monthly=monthly, paid=final.paid, end=final.assets,
                       net=final.assets-final.paid, ann=final.nav**(365.25/len(frame))-1,
                       dd=dd.max(), peak_gross=frame.gross.max(),
                       **trades.drop(columns=["symbol", "hours"]).sum().to_dict())
            history.append(row)
            print(monthly, name, round(row["end"]), round(row["ann"], 4), flush=True)
            if name == "recent":
                continue
            scenarios = [(name, {})]
            if name == "base":
                scenarios += [("fade30", dict(fade=.3)), ("fade50", dict(fade=.5)),
                              ("fade70", dict(fade=.7)), ("gap40", dict(gap=.4)),
                              ("gap60", dict(gap=.6)), ("block1", dict(block=1)),
                              ("block12", dict(block=12)), ("since23", {})]
            if name == "slip10":
                scenarios += [("combined", dict(fade=.5, gap=.4))]
            for case, params in scenarios:
                sample = frame.loc["2023":] if case == "since23" else frame
                paths = simulate(sample, monthly, **params)
                outcomes.append(dict(case=case, **summary(paths, monthly)))
                paths.to_csv(ROOT / f"paths-{case}-{monthly}.csv.gz", index=False)
    pd.DataFrame(history).to_csv(ROOT / "history.csv", index=False)
    pd.DataFrame(outcomes).to_csv(ROOT / "summary.csv", index=False)
    files = sorted(ARCHIVES.glob("*.zip")) + [ROOT.parent / "cycle" / f"{s}.csv.gz" for s in SPECS]
    with (ROOT / "inputs.sha256").open("w") as manifest:
        for f in files:
            manifest.write(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n")


if __name__ == "__main__":
    main()
