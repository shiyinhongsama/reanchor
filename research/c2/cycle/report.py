import zipfile

import numpy as np
import pandas as pd
from research import out, symbols

html = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>跨周期验证 · ReAnchor</title><style>body{font:15px/1.7 system-ui;font-variant-numeric:tabular-nums;color:#153247;max-width:1130px;background:#f2f6f7;margin:auto;padding:18px}header,section{background:white;border-radius:14px;padding:22px;margin:12px 0}header{background:#113048;color:white}small{letter-spacing:2px;color:#90e5d1}h1,h2{font-size:22px;margin:6px 0}h2{font-size:18px}div{overflow:auto}table{width:100%;text-align:right;font-size:14px;white-space:nowrap;border-collapse:collapse}th,td{padding:7px;border-bottom:1px solid #e3eaed}th{background:#eff5f6}tr:hover{background:#e6f7ee}svg{width:100%;min-width:780px}p{max-width:95ch}</style>
<header><small>REANCHOR　/　RESEARCH 04</small><h1>固定参数跨周期验证　2020.11 — 2026.10</h1>增加早期数据后，C2 全期复合年化 47.69%，最大回撤 26.21%。C3 最大回撤较小，但其净利润约 78% 来自 SOL。</header>"""


def table(a):
    d = a.copy()
    for c in d:
        if c in ["累计", "年化", "回撤", "最差日"] or str(c).isdigit():
            d[c] = d[c].map("{:.2%}".format)
        elif c in ["多头", "空头", "BTC", "ETH", "SOL"]:
            d[c] = d[c].map("{:,.0f}".format)
        elif c == "敞口峰值":
            d[c] = d[c].map("{:.2f}×".format)
    return "<div>" + d.to_html(border=0, index=False) + "</div>"


def section(title, desc, content):
    return "<section><h2>" + title + "</h2><p>" + desc + "</p>" + content + "</section>"


def summary(label):
    z = pd.read_csv(out / (label + "_summary.csv"))
    c = pd.read_csv(out / (label + "_curves.csv"), index_col=0, parse_dates=[0])
    a = z[z.year == "all"].set_index("strategy").loc[c.columns]
    b = (
        z[z.year != "all"]
        .pivot(index="strategy", columns="year", values="total")
        .loc[c.columns]
    )
    np.testing.assert_allclose((1 + b).prod(axis=1), c.iloc[-1] / 10000)
    np.testing.assert_allclose(a.long + a.short, c.iloc[-1] - 10000)
    np.testing.assert_allclose(
        a[[s for s in symbols if s in a]].sum(axis=1), c.iloc[-1] - 10000
    )
    return (
        a.rename_axis("方案")
        .reset_index()
        .rename(
            columns=dict(
                total="累计",
                annual="年化",
                dd="回撤",
                trades="笔数",
                loss_run="连亏",
                gross_peak="敞口峰值",
                worst_day="最差日",
                long="多头",
                short="空头",
                peak="前高",
                low="谷底",
                recovered="收复前高",
                recovery_days="谷底后天数",
                underwater_days="前高后天数",
            )
        ),
        b.rename_axis("方案").reset_index(),
        c,
    )


a, b, c = summary("whole")
colors = ["#7b879b", "#be793a", "#007965", "#2866ba"]
legend = "　".join(f'<b style="color:{v}">{k}</b>' for k, v in zip(c, colors))


def graph(dd=False):
    g = '<div><svg viewBox="0 0 1050 265">'
    for j in range(5):
        y = 15 + 50 * j
        label = f"{-15 * j}%" if dd else f"{30000 * (4 - j):,}"
        g += f'<text x="0" y="{y + 5}">{label}</text><path d="M78 {y}H1030" stroke="#dae5e9"/>'
    for year in range(2021, 2027):
        x = 78 + c.index.searchsorted(pd.Timestamp(f"{year}-01-01", tz="UTC")) * 952 / (
            len(c) - 1
        )
        g += f'<text x="{x}" y="246">{year}</text><path d="M{x} 15V215" stroke="#e8edef"/>'
    for k, col in zip(c, colors):
        x = c[k].values
        yy = (
            15 - (x / np.maximum.accumulate(np.r_[1e4, x])[1:] - 1) * 200 / 0.6
            if dd
            else 215 - x * 200 / 120000
        )
        assert yy.min() > 0 and yy.max() < 220
        pts = " ".join(
            f"{78 + j * 952 / (len(x) - 1):.1f},{v:.1f}" for j, v in enumerate(yy)
        )
        g += f'<polyline points="{pts}" stroke="{col}" fill="none" stroke-width="1.6"/>'
    return g + "</svg></div>"


cols = ["方案", "累计", "年化", "回撤", "最差日", "敞口峰值", "笔数", "连亏"]
html += section(
    "三币连续复利 · 账户权益 USDT",
    "2020-11-14 至 2026-10-31，初始 10,000 USDT。敞口峰值按日末未平仓名义价值绝对值之和除以组合权益。",
    table(a[cols]) + legend + graph() + table(b),
)
html += section(
    "回撤及恢复",
    "每条曲线均相对于自身历史高点。恢复时间只针对最大回撤事件。",
    legend
    + graph(True)
    + table(
        a[["方案", "回撤", "前高", "谷底", "收复前高", "谷底后天数", "前高后天数"]]
    ),
)
html += section(
    "净利润归因 · USDT",
    "多空和币种为同一笔利润的两种拆分。按逐日盯市与当月资金分配计算。",
    table(a[["方案", "多头", "空头", *symbols]]),
)
for label, title, note in [
    (
        "early",
        "前段独立检验 · 三币",
        "2020-11-14 至 2022-12-31，固定原参数，期末清仓。",
    ),
    (
        "bear",
        "2022 年空仓重启 · 三币",
        "2022-01-01 至 2022-12-31。与连续运行相比，重置持仓、VT 和币种权重。",
    ),
    ("wholePair", "全期去掉 SOL", "与三币主表同区间，BTC、ETH 初始各半。"),
    (
        "pair20",
        "2020 年双币补充",
        "2020-03-01 至年底。SOL 尚无完整历史，双币结果不能直接拼到三币组合。",
    ),
    ("base", "原研究样本复核", "2023-03-02 至 2026-10-31，逐日复现上一轮四条曲线。"),
]:
    q, _, _ = summary(label)
    html += section(
        title,
        note,
        table(q[[k for k in cols if k != "年化" or label not in ("bear", "pair20")]])
        + table(q[["方案", "多头", "空头"] + [s for s in symbols if s in q]]),
    )
html += section(
    "参数与局限",
    "全程不重新选参。EMA 为日线 EMA15 回踩、8 根斜率、3 ATR。C 为 EMA 60% 加 12H 布林 40%（20 根、2 倍标准差、3 ATR）。C2、C3 为 EMA 30% 加 4H 布林 70%（30 根、3 倍标准差、1.5 ATR）。C3 要求突破前 10 根中曾有相对带宽处于 60 根滚动最低 20%。",
    """<p>UTC 小时线，预热 60 天。收盘信号下一根开盘执行，同信号只平仓。策略内部币种初始等权独立复利，策略之间月初恢复权重。风险基数 5%，VT 1.25，名义杠杆上限 3 倍，双边各计手续费 0.05% 与滑点 0.02%。连亏按退出 K 线开盘时间、币种、策略依次排序，同根内顺序为约定。每日收盘回撤及敞口不涵盖盘中峰值。未计实际资金费、再平衡摩擦、取整、强平、净仓抵消。</p><p>2020–2022 年取自<a href="https://github.com/binance/binance-public-data">币安官方公开数据</a>的 USDT 永续合约，月包中 SOL 缺失的 5 天用日包补齐。2023 年起使用仓库原始数据。早段是向前补历史的检验，后段已用于参数筛选，整体并非前瞻验证。</p>""",
)
(out / "cycle.html").write_text(html + "</html>")
with zipfile.ZipFile(out.parent / "cycle.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in out.iterdir():
        if f.suffix in (".csv", ".py", ".txt", ".html", ".gz"):
            z.write(f, f.name)
