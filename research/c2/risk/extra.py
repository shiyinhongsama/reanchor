from itertools import product
from multiprocessing import Pool

import numpy as np
import pandas as pd
from native import back

from risk import dates, measures, params, root, syms

params["risk"] = params.risk.astype(float)
params.loc[852, "risk"] = 2.7
if __name__ == "__main__":
    args = list(product([852], syms, [24, 4], [False, True]))
    with Pool(6) as pool:
        results = dict(zip(args, pool.map(back, args)))
    for stress in [False, True]:
        legs = np.array(
            [
                np.mean([results[852, s, h, stress] for s in syms], axis=0)
                for h in [24, 4]
            ]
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
        print(stress, measures(a[:, None]))
        pd.Series(a, index=dates).to_csv(
            root / ("risk27_stress.csv" if stress else "risk27.csv")
        )
