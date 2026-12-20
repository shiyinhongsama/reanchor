"""Run the offline ReAnchor studies from the project venv."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
OUTPUT = HERE / "output"
STAGES = {
    "baseline": ["scan", "verify", "annual"],
    "study": ["research", "analyze", "report"],
    "blend": ["folds", "compare", "report"],
    "squeeze": ["run", "score", "near", "verify", "report"],
    "cycle": ["data", "analyze", "extend", "drop", "report"],
    "risk": ["risk", "native", "extra", "mc", "fine", "report"],
}


def stage(name, download=False, *, data_only=False):
    dest = OUTPUT / name
    dest.mkdir(parents=True, exist_ok=True)
    if name == "blend":
        for leg in ("1D_0", "1D_5", "12H_6", "12H_2"):
            for part in ("train", "test", "full", "stress"):
                shutil.copyfile(
                    OUTPUT / "study" / f"{leg}_{part}_eq.csv",
                    dest / f"{leg}_{part}_eq.csv",
                )
    if name == "risk":
        for file in [
            "BTC.csv.gz",
            "ETH.csv.gz",
            "SOL.csv.gz",
            "whole_curves.csv",
            "whole_trades.csv",
        ]:
            shutil.copyfile(OUTPUT / "cycle" / file, dest / file)
    steps = ["data"] if data_only else STAGES[name]
    if name == "small" and download:
        steps = ["funding", *steps]
    if name == "cycle":
        if download:
            steps = ["fetch", "repair", *steps]
        elif not (dest / "raw").exists():
            raise SystemExit(
                "Missing cycle/raw. Use --download to fetch public Binance archives."
            )
    env = dict(
        os.environ,
        C2_OUTPUT=str(dest),
        OPENBLAS_NUM_THREADS="1",
        PYTHONPATH=os.pathsep.join(
            map(str, [BACKEND, HERE, HERE / "study", HERE / "squeeze"])
        ),
    )
    for step in steps:
        print(f"Running {name}/{step}", flush=True)
        subprocess.run(
            [sys.executable, HERE / name / (step + ".py")],
            cwd=BACKEND,
            env=env,
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["all", "check", "small", *STAGES])
    parser.add_argument(
        "--download",
        action="store_true",
        help="Fetch public hourly archives and, for small, funding rates",
    )
    args = parser.parse_args()
    if args.stage == "small":
        stage("cycle", args.download, data_only=True)
        STAGES["small"] = ["test_small", "study_small", "report"]
        stage("small", args.download)
        sys.exit(0)
    if args.stage == "check":
        STAGES["study"] = ["check"]
        stage("study")
        sys.exit(0)
    for selected in STAGES if args.stage == "all" else [args.stage]:
        stage(selected, args.download)
