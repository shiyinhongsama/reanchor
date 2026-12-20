"""Render self-contained report from the two aggregate result files."""
import pandas as pd

from funding import ROOT

history = pd.read_csv(ROOT / "history.csv")
summary = pd.read_csv(ROOT / "summary.csv")
template = (ROOT.parents[1] / "small" / "report.html").read_text(encoding="utf-8")
report = template.replace("__HISTORY__", history.to_json(orient="records")).replace(
    "__SUMMARY__", summary.to_json(orient="records"))
(ROOT / "ten-year.html").write_text(report, encoding="utf-8")
print(ROOT / "ten-year.html")
