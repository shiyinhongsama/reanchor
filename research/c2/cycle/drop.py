from analyze import study
from research import symbols

for s in symbols:
    study(
        "no" + s,
        [a for a in symbols if a != s],
        "2023-01-01",
        "2023-03-02",
        "2026-11-01",
    )
