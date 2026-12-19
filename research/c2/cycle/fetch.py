import io
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests

from paths import output

root = output / "raw"
root.mkdir(exist_ok=True)


def get(key):
    s, m = key
    f = root / f"{s}USDT-1h-{m}.zip"
    if f.exists():
        return
    u = f"https://data.binance.vision/data/futures/um/monthly/klines/{s}USDT/1h/{f.name}"
    for direct in [True, False, True]:
        try:
            with requests.Session() as cli:
                cli.trust_env = not direct
                a = cli.get(u, timeout=10)
                if a.status_code == 404:
                    print("missing", f.name, flush=True)
                    return
                a.raise_for_status()
                assert zipfile.ZipFile(io.BytesIO(a.content)).testzip() is None
                f.write_bytes(a.content)
                print("ok", f.name, flush=True)
                return
        except (requests.RequestException, zipfile.BadZipFile) as e:
            reason = str(e)
    print("failed", f.name, reason[:120], flush=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(6) as pool:
        list(
            pool.map(
                get,
                [
                    (s, f"{y}-{m:02d}")
                    for y in (2022, 2021, 2020)
                    for m in range(1, 13)
                    for s in ["BTC", "ETH", "SOL"]
                ],
            )
        )
