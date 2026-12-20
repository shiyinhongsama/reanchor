"""Optional public Binance UM monthly archives. No account or trading API."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1] / "output" / "small"
ARCHIVES = ROOT / "funding"


def download(name):
    target = ARCHIVES / name
    if target.exists():
        return
    url = "https://data.binance.vision/data/futures/um/monthly/fundingRate/"
    for env in (False, True, False):
        try:
            with requests.Session() as http:
                http.trust_env = env
                r = http.get(url + name.split("-")[0] + "/" + name, timeout=15)
                if r.status_code == 404:
                    break
                r.raise_for_status()
                with ZipFile(BytesIO(r.content)) as archive:
                    if archive.testzip() or len(archive.namelist()) != 1:
                        continue
                target.write_bytes(r.content)
                return
        except (requests.RequestException, BadZipFile):
            continue
    print("Missing", name, flush=True)


if __name__ == "__main__":
    ARCHIVES.mkdir(parents=True, exist_ok=True)
    jobs = [f"{s}USDT-fundingRate-{month}.zip" for s in ("BTC", "ETH", "SOL")
            for month in pd.period_range("2020-11", "2026-11", freq="M")]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(download, jobs))
    print(len(list(ARCHIVES.glob("*.zip"))), "archives")
