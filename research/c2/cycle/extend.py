from analyze import study
from research import symbols

if __name__ == "__main__":
    study("early", symbols, "2020-09-15", "2020-11-14", "2023-01-01")
    study("pair20", symbols[:2], "2020-01-01", "2020-03-01", "2021-01-01")
    study("bear", symbols, "2021-11-02", "2022-01-01", "2023-01-01")
    study("whole", symbols, "2020-09-15", "2020-11-14", "2026-11-01")
    study("earlyPair", symbols[:2], "2020-01-01", "2020-03-01", "2023-01-01")
    study("wholePair", symbols[:2], "2020-09-15", "2020-11-14", "2026-11-01")
