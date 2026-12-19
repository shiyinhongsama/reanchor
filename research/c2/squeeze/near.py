from itertools import product
from multiprocessing import Pool

import pandas as pd
from research import out
from run import cols, run
from score import blend, cut, dates, ema, metric, seg


def check(p):
    b, t = run(p, fast=True)
    a = blend(E, b, 0.3, dates)
    return dict(
        zip(cols, p),
        **metric(a),
        fit=metric(a[:cut])["calmar"],
        later=metric(seg(a, cut, len(a)))["total"],
    )


if __name__ == "__main__":
    E = ema("full")
    pp = list(
        product([4], [25, 30, 35], [2.75, 3.0, 3.25], [1.25, 1.5, 1.75], [1], [0])
    )
    with Pool(7) as pool:
        f = pd.DataFrame(pool.map(check, pp))
    f.to_csv(out / "neighbors.csv", index=False)
    print(f[["annual", "dd", "calmar", "later"]].describe().round(4))
    print((f.annual > 0.4039).sum(), ((f.annual > 0.4039) & (f.dd > -0.3249)).sum())
