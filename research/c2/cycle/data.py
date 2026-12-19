import hashlib

import pandas as pd
from research import inputs, out, symbols


def build():
    logs = []
    for i, s in enumerate(symbols):
        files = sorted((out / "raw").glob(s + "USDT*.zip")) + sorted(
            (out / "raw").glob(s + "-*.csv")
        )
        parts = []
        for f in files:
            x = pd.read_csv(
                f,
                compression="infer",
                header=None,
                usecols=list(range(6)),
                low_memory=False,
            )
            x = x[pd.to_numeric(x[0], errors="coerce").notna()].astype(float)
            x.columns = ["open_time", "open", "high", "low", "close", "volume"]
            x.open_time = pd.to_datetime(
                x.open_time.astype("int64"), unit="ms", utc=True
            )
            logs.append(
                [
                    f.name,
                    len(x),
                    x.open_time.min(),
                    x.open_time.max(),
                    hashlib.sha256(f.read_bytes()).hexdigest(),
                ]
            )
            parts.append(x)
        a = (
            pd.concat(parts + [pd.read_csv(inputs[i], parse_dates=["open_time"])])
            .set_index("open_time")
            .sort_index()
        )
        assert (
            a.index.is_unique
            and a.notna().all().all()
            and (a.low > 0).all()
            and (a.high >= a[["open", "close", "low"]].max(axis=1)).all()
            and (a.low <= a[["open", "close"]].min(axis=1)).all()
        )
        gaps = pd.date_range(a.index.min(), a.index.max(), freq="h").difference(a.index)
        print(s, a.index[0], a.index[-1], len(gaps), gaps[:3], gaps[-3:])
        if len(gaps):
            raise ValueError(f"{s}: {len(gaps)} missing hours. Retry --download.")
        a.to_csv(out / (s + ".csv.gz"))
    pd.DataFrame(logs, columns=["file", "rows", "start", "end", "sha256"]).to_csv(
        out / "manifest.csv", index=False
    )


if __name__ == "__main__":
    build()
