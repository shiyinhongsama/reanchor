"""生成初始止损修复的新旧对照报告；只读取已归档的同数据实验结果。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OLD, NEW = ROOT / "old", ROOT / "new"


def pct(value, digits=2):
    return "N/A" if value is None or pd.isna(value) else f"{value * 100:+.{digits}f}%"


def pp(value):
    return "N/A" if value is None or pd.isna(value) else f"{value * 100:+.2f}pp"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def curve_metrics(folder, tag, kind="pullback", bars_per_year=365):
    frame = pd.read_csv(folder / f"backtest_{kind}_{tag}.csv", parse_dates=["open_time"])
    equity = frame.set_index("open_time")["equity"].dropna()
    trades = pd.read_csv(folder / f"trades_{kind}_{tag}.csv")
    returns = equity.pct_change().dropna()
    # 与原研究脚本一致：年化区间包含指标预热段，收益从首个有效净值起算。
    years = (frame.open_time.iloc[-1] - frame.open_time.iloc[0]).total_seconds() / (365 * 24 * 3600)
    total = equity.iloc[-1] / equity.iloc[0] - 1
    return {
        "total_return": float(total),
        "annualized": float((1 + total) ** (1 / years) - 1),
        "sharpe": float(returns.mean() / returns.std() * np.sqrt(bars_per_year)),
        "max_drawdown": float((equity / equity.cummax() - 1).min()),
        "trades": int(len(trades)),
    }


def vt_rows():
    old = pd.read_csv(OLD / "vt125_scan.csv").set_index(["ma_type", "ema_n", "slope_k"])
    new = pd.read_csv(NEW / "vt125_scan.csv").set_index(["ma_type", "ema_n", "slope_k"])
    keys = [("ema", 15, 10), ("ema", 15, 8), ("ema", 20, 8)]
    fields = ["full_total_return", "full_annualized", "full_max_drawdown", "full_trades", "oos_annualized"]
    selected = []
    for key in keys:
        selected.append({"key": f"{key[0]}{key[1]}/K{key[2]}",
                         "old": old.loc[key, fields].to_dict(),
                         "new": new.loc[key, fields].to_dict()})
    champion = {}
    for label, frame in (("old", old), ("new", new)):
        row = frame.sort_values("full_annualized", ascending=False).iloc[0]
        name = frame.sort_values("full_annualized", ascending=False).index[0]
        champion[label] = {"key": f"{name[0]}{name[1]}/K{name[2]}", **row[fields].to_dict()}
    return old, new, {"selected": selected, "champion": champion}


def wf_results():
    old = pd.read_csv(OLD / "vt125_walkforward_summary.csv").set_index("series")
    new = pd.read_csv(NEW / "vt125_walkforward_summary.csv").set_index("series")
    fields = ["total_return", "annualized", "max_drawdown", "trades"]
    rows = [{"series": key, "old": old.loc[key, fields].to_dict(), "new": new.loc[key, fields].to_dict()}
            for key in ("FIXED_K8", "FIXED_K10", "WF_CALMAR")]
    old_folds = pd.read_csv(OLD / "vt125_walkforward_folds.csv")
    new_folds = pd.read_csv(NEW / "vt125_walkforward_folds.csv")
    return {"rows": rows,
            "old_selection": old_folds.selected.value_counts().to_dict(),
            "new_selection": new_folds.selected.value_counts().to_dict()}


def atr_results(old_log, new_log):
    pattern = re.compile(r"^(现状 peak锚定|v1 同向每日重锚|v2 持续3日才重锚)\s+"
                         r"([+\-\d.]+)%\s+([\-\d.]+)\s+([+\-\d.]+)%")
    def parse(text):
        found = {}
        for line in text.splitlines():
            match = pattern.match(line.strip())
            if match:
                found[match.group(1)] = {"annualized": float(match.group(2)) / 100,
                                         "sharpe": float(match.group(3)),
                                         "max_drawdown": float(match.group(4)) / 100}
        return found
    old, new = parse(old_log), parse(new_log)
    return [{"variant": key, "old": old[key], "new": new[key]} for key in old]


def selected_lines(text, prefixes):
    return [line.strip() for line in text.splitlines()
            if any(line.strip().startswith(prefix) for prefix in prefixes)]


old_log = (OLD / "research_suite.log").read_text(encoding="utf-8")
new_log = (NEW / "research_suite.log").read_text(encoding="utf-8")
old_vt, new_vt, vt = vt_rows()
wf = wf_results()
atr = atr_results(old_log, new_log)

main = []
for symbol in ("btc", "ethusdt", "solusdt"):
    main.append({"experiment": f"日线 EMA20/K8 · {symbol}",
                 "old": curve_metrics(OLD, f"main_{symbol}"),
                 "new": curve_metrics(NEW, f"main_{symbol}")})
main.append({"experiment": "4h EMA50/K5 · BTC",
             "old": curve_metrics(OLD, "default_4h_btc"),
             "new": curve_metrics(NEW, "default_4h_btc")})
main.append({"experiment": "纯斜率趋势对照 · BTC（无 ATR 初始止损）",
             "old": curve_metrics(OLD, "trend_control_btc", kind="trend"),
             "new": curve_metrics(NEW, "trend_control_btc", kind="trend")})

other_prefixes = (
    "raw    三品种均值", "sm3    三品种均值", "sm5    三品种均值", "conf2  三品种均值",
    "平台:", "三品种组合 EMA20/k8", "Fixed risk (no VT)", "Vol target",
    "WF 动态选参累计收益", "[v0 一次性]", "[v1 一次性]", "[v0 定投]", "[v1 定投]",
)
other = {"old": selected_lines(old_log, other_prefixes),
         "new": selected_lines(new_log, other_prefixes)}

data_files = ["btc_1h.csv", "ethusdt_1h.csv", "solusdt_1h.csv",
              "btc_1h_bear.csv", "ethusdt_1h_bear.csv", "solusdt_1h_bear.csv"]
data_identical = all(sha(OLD / name) == sha(NEW / name) for name in data_files)
noise_scan_same = sha(ROOT / "new_before_vt_noise/vt125_scan.csv") == sha(NEW / "vt125_scan.csv")
noise_wf_same = (sha(ROOT / "new_before_vt_noise/vt125_walkforward_summary.csv")
                 == sha(NEW / "vt125_walkforward_summary.csv"))

report = {
    "data_identical": data_identical,
    "vt_noise_threshold_changed_standard_results": not (noise_scan_same and noise_wf_same),
    "vt125": vt, "vt125_walkforward": wf, "atr_reset": atr,
    "single_symbol_and_control": main, "other_output": other,
}
(ROOT / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

lines = [
    "# 初始止损前视修复：新旧回测对照",
    "",
    "> 旧版在成交 K 线开盘时使用该 K 线尚未产生的收盘价计算初始止损；新版统一使用信号 K 线 t−1 收盘价。所有实验使用相同输入数据和参数。",
    "",
    "## 核对范围",
    "",
    f"- 六份输入数据逐字节一致：{data_identical}。",
    "- 覆盖 VT 1.25 的 80 组参数扫描、VT 走步验证、ATR v0/v1/v2、三品种、4h、12h/2D、斜率平滑、稳健性、波动率目标、DCA 与组合检查。",
    f"- VT 浮点阈值修复改变了常规 VT 扫描／走步结果：{not (noise_scan_same and noise_wf_same)}。",
    "",
    "## 1. VT 1.25 参数扫描",
    "",
    f"- 旧冠军：**{vt['champion']['old']['key']}**，年化 {pct(vt['champion']['old']['full_annualized'])}。",
    f"- 新冠军：**{vt['champion']['new']['key']}**，年化 {pct(vt['champion']['new']['full_annualized'])}。",
    "",
    "| 参数 | 年化 旧→新 | 年化差 | 最大回撤 旧→新 | OOS 年化 旧→新 | 交易数 旧→新 |",
    "|---|---:|---:|---:|---:|---:|",
]
for row in vt["selected"]:
    o, n, key = row["old"], row["new"], row["key"]
    lines.append(f"| {key} | {pct(o['full_annualized'])} → {pct(n['full_annualized'])} | "
                 f"{pp(n['full_annualized'] - o['full_annualized'])} | "
                 f"{pct(o['full_max_drawdown'])} → {pct(n['full_max_drawdown'])} | "
                 f"{pct(o['oos_annualized'])} → {pct(n['oos_annualized'])} | "
                 f"{int(o['full_trades'])} → {int(n['full_trades'])} |")

lines += [
    "",
    "## 2. VT 1.25 走步验证",
    "",
    f"- 旧选参次数：{wf['old_selection']}；新选参次数：{wf['new_selection']}。",
    "",
    "| 序列 | 累计收益 旧→新 | 年化 旧→新 | 最大回撤 旧→新 | 交易数 旧→新 |",
    "|---|---:|---:|---:|---:|",
]
for row in wf["rows"]:
    o, n = row["old"], row["new"]
    lines.append(f"| {row['series']} | {pct(o['total_return'])} → {pct(n['total_return'])} | "
                 f"{pct(o['annualized'])} → {pct(n['annualized'])} | "
                 f"{pct(o['max_drawdown'])} → {pct(n['max_drawdown'])} | "
                 f"{int(o['trades'])} → {int(n['trades'])} |")

lines += [
    "",
    "## 3. ATR 重锚核心实验（三品种均值）",
    "",
    "| 变体 | 年化 旧→新 | 年化差 | Sharpe 旧→新 | 最大回撤 旧→新 |",
    "|---|---:|---:|---:|---:|",
]
for row in atr:
    o, n = row["old"], row["new"]
    lines.append(f"| {row['variant']} | {pct(o['annualized'], 1)} → {pct(n['annualized'], 1)} | "
                 f"{pp(n['annualized'] - o['annualized'])} | {o['sharpe']:.2f} → {n['sharpe']:.2f} | "
                 f"{pct(o['max_drawdown'], 1)} → {pct(n['max_drawdown'], 1)} |")

lines += [
    "",
    "## 4. 单品种与无止损对照",
    "",
    "| 实验 | 总收益 旧→新 | 年化 旧→新 | 最大回撤 旧→新 | 交易数 旧→新 |",
    "|---|---:|---:|---:|---:|",
]
for row in main:
    o, n = row["old"], row["new"]
    lines.append(f"| {row['experiment']} | {pct(o['total_return'], 1)} → {pct(n['total_return'], 1)} | "
                 f"{pct(o['annualized'], 1)} → {pct(n['annualized'], 1)} | "
                 f"{pct(o['max_drawdown'], 1)} → {pct(n['max_drawdown'], 1)} | "
                 f"{o['trades']} → {n['trades']} |")

lines += [
    "",
    "## 5. 其余关键原始输出",
    "",
    "以相同顺序提取新旧日志；完整日志和所有网格 CSV 保留在本目录 old/ 与 new/ 下。",
    "",
    "| 序号 | 旧输出 | 新输出 |",
    "|---:|---|---|",
]
for index, (old_line, new_line) in enumerate(zip(other["old"], other["new"]), start=1):
    old_cell, new_cell = old_line.replace("|", "\\|"), new_line.replace("|", "\\|")
    lines.append(f"| {index} | `{old_cell}` | `{new_cell}` |")

lines += [
    "",
    "## 结论口径",
    "",
    "修复不是统一提高或降低收益，而是纠正初始止损，使部分交易路径发生变化。参数排名和走步选参可能改变，旧论文与旧存档中的对应数字应以本次修复后重跑为准。",
]
(ROOT / "Initial_Stop_Fix_Comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(ROOT / "Initial_Stop_Fix_Comparison.md")
print(ROOT / "comparison.json")
