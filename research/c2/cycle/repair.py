import csv
import datetime as dt
import io
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

import requests
from fetch import root


def rows(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        return {
            int(a[0]): a[:6]
            for a in csv.reader(StringIO(z.read(z.namelist()[0]).decode()))
            if a[0].isdigit()
        }


def download(url):
    for direct in (True, False):
        try:
            with requests.Session() as c:
                c.trust_env = not direct
                a = c.get(url, timeout=12)
                if a.ok:
                    return rows(a.content)
        except (requests.RequestException, zipfile.BadZipFile):
            continue
    return {}


def patch(key):
    s, date, need = key
    base = "https://data.binance.vision/data/futures/um/"
    for freq, period, h in [
        ("daily", date, "1h"),
        ("monthly", date[:7], "15m"),
        ("monthly", date[:7], "5m"),
        ("daily", date, "15m"),
        ("monthly", date[:7], "1m"),
    ]:
        path = f"{freq}/klines/{s}USDT/{h}/{s}USDT-{h}-{period}.zip"
        vals = download(base + path)
        if not vals:
            continue
        step = 60 if h == "1h" else int(h[:-1])
        add = []
        for t in sorted(need):
            if not all(j in vals for j in range(t, t + 3600000, step * 60000)):
                break
            r = [vals[j] for j in range(t, t + 3600000, step * 60000)]
            add.append(
                [
                    t,
                    r[0][1],
                    max(float(x[2]) for x in r),
                    min(float(x[3]) for x in r),
                    r[-1][4],
                    sum(float(x[5]) for x in r),
                ]
            )
        if len(add) == len(need):
            print(s, date, path, len(add), flush=True)
            with (root / f"{s}-{date}.csv").open("w") as f:
                csv.writer(f).writerows(add)
            return
    print("failed", s, date, flush=True)


if __name__ == "__main__":
    keys = []
    for s in ["BTC", "ETH", "SOL"]:
        stamps = set()
        for f in root.glob(s + "*.zip"):
            stamps.update(rows(f.read_bytes()))
        if not stamps:
            raise ValueError(f"No archives for {s}. Check fetch logs.")
        holes = defaultdict(list)
        for t in range(min(stamps), 1672531200000, 3600000):
            if t not in stamps:
                holes[
                    dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc)
                    .date()
                    .isoformat()
                ].append(t)
        print(s, "missing", len(holes), list(holes)[:10], flush=True)
        for d, v in holes.items():
            if not (root / f"{s}-{d}.csv").exists():
                keys.append((s, d, v))
    if len(keys) < 50:
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(patch, keys))
