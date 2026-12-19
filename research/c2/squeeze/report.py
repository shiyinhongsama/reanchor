import zipfile

import numpy as np
import pandas as pd
from research import out
from run import grid, run
from score import blend, ema, metric

names = {
    "EMA": "纯日线 EMA",
    "C": "原 C",
    "Squeeze": "原 C 加收缩",
    "PlainBest": "4H 普通突破",
    "Matched": "4H 同参数加收缩 †",
    "TightBest": "收缩组训练冠军",
    "RollPlain": "普通组滚动选参",
    "RollTight": "收缩组滚动选参",
}
colors = [
    "#74889f",
    "#c37428",
    "#8579ab",
    "#007769",
    "#2461ad",
    "#b95356",
    "#007769",
    "#2461ad",
]
html = """<!DOCTYPE html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReAnchor · 布林收缩验证</title><style>body{max-width:1130px;padding:16px;margin:auto;background:#f1f5f6;color:#183343;font:15px/1.7 system-ui;font-variant-numeric:tabular-nums}section,header{padding:22px 26px;border-radius:15px;background:white;margin:15px 0}header{background:#123445;color:white}small{color:#94e5cc;letter-spacing:2px}h1,h2{margin:5px 0;font-size:24px}h2{font-size:19px}div{overflow-x:auto}svg{width:100%;min-width:680px}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:14px;text-align:right}td,th{padding:8px;border-bottom:1px solid #e1e9eb}th{background:#f0f6f7}td:first-child,th:first-child{text-align:left}tr:hover{background:#edf9f5}p{max-width:95ch}</style><header><small>REANCHOR / RESEARCH 03</small><h1>收缩过滤能改善布林突破吗？</h1>6,720 对同参数比较中，69.23% 的组合回撤变小，31.59% 年化提高，43.18% 的 Calmar 提高。权重与参数大量重叠，这些比例不代表独立试验的成功概率。</header>
<section><h2>读图说明</h2>原 C 为日线 EMA 60% 加 12H 布林 40%（20 根、2 倍标准差、3 ATR）。普通组按截至 2025 年底 Calmar 选出日线 EMA 30% 加 4H 布林 70%（30 根、3 倍标准差、1.5 ATR）。† 为事后固定该规则，只开启收缩过滤。收缩组单独选出的训练冠军也是 30/70，但布林使用 4H、30 根、1.5 倍标准差、3 ATR，表现依赖 SOL。以上均为一根确认。</section>"""
df = pd.read_csv(out / "results.csv")
for part, title, note in [
    (
        "full",
        "全期净值与年度收益",
        "2023-03-02 至 2026-10-31，起始资金 10,000 USDT，首尾为部分年度。曲线展示原 C、纯 EMA 与两条同参数 4H 曲线。",
    ),
    (
        "test",
        "2026 年前十个月单独起跑",
        "保留指标预热，重置持仓、币种权重及 VT 历史。此时段已用于前期研究。",
    ),
    (
        "stress",
        "全期成本压力",
        "单边滑点提高至 0.10%，加入每 8 小时固定资金费率 0.01%，多付空收。",
    ),
    (
        "walk",
        "10 段滚动验证",
        "2024-05 起，每段用此前 12 个月 Calmar 在组内选参，随后跑 3 个月。使用连续策略净值模拟换权，不重置持仓，不另计切换摩擦。滚动行评估选参方法，与固定冠军分开解读。",
    ),
]:
    curves = pd.read_csv(out / (part + "_curves.csv"), index_col=0, parse_dates=[0])
    if part != "walk":
        a, t = run(grid[1777], part)
        curves["Matched"] = blend(ema(part), a, 0.3, curves.index) * 10000
    curves.to_csv(out / (part + "_detail.csv"))
    html += f"<section><h2>{title}</h2><p>{note}</p>"
    if part == "full":
        show = ["EMA", "C", "PlainBest", "Matched"]
        high = curves[show].max().max() * 1.04
        html += (
            "　".join(
                f'<b style="color:{colors[list(names).index(n)]}">{names[n]}</b>'
                for n in show
            )
            + '<div><svg viewBox="0 0 1050 296">'
        )
        for i in range(5):
            y = 260 - i * 60
            html += f'<path d="M75 {y}H1030" stroke="#dde6e7"/><text x="2" y="{y + 5}">{high * i / 4:,.0f}</text>'
        for n in show:
            pts = " ".join(
                f"{75 + 955 * i / len(curves):.1f},{260 - v / high * 240:.1f}"
                for i, v in enumerate(np.r_[10000, curves[n]])
            )
            html += f'<polyline points="{pts}" fill="none" stroke="{colors[list(names).index(n)]}" stroke-width="1.8"/>'
        html += '<text x="75" y="286">2023-03</text><text x="1030" y="286" text-anchor="end">2026-10</text></svg></div>'
    html += (
        "<div><table><tr><th>方案</th><th>累计</th><th>年化</th><th>最大回撤</th><th>Calmar</th>"
        + (
            "".join(f"<th>{y}</th>" for y in range(2023, 2027))
            if part == "full"
            else ""
        )
        + "</tr>"
    )
    for n, label in names.items():
        if n not in curves:
            continue
        m = metric(curves[n].values / 10000)
        if n != "Matched":
            np.testing.assert_allclose(
                m["annual"], df[(df.name == n) & (df.part == part)].annual.iloc[0]
            )
        a = curves[n].groupby(curves.index.year).last()
        html += (
            "<tr><td>"
            + label
            + "</td>"
            + "".join(f"<td>{v:.2%}</td>" for v in list(m.values())[:3])
            + f"<td>{m['calmar']:.2f}</td>"
            + (
                "".join(f"<td>{v:.2%}</td>" for v in a / a.shift(fill_value=10000) - 1)
                if part == "full"
                else ""
            )
            + "</tr>"
        )
    html += "</table></div></section>"
html += "<section><h2>4H 普通突破的邻近参数</h2>固定 30/70，窗口 25、30、35，标准差倍数 2.75、3、3.25，ATR 倍数 1.25、1.5、1.75。27 组中 18 组全期年化和回撤均优于原 C，年化中位数 43.78%，范围 26.33% 至 74.48%。这是事后敏感性检查。</section><section><h2>研究口径</h2>仓库三币小时线 UTC 合成。EMA15 回踩、斜率 8，布林带外连续收盘确认、中轨反向退出。收缩要求确认开始前 10 根内至少一次相对带宽处于最近 60 根的最低 20%（至少 30 个有效值）。信号均在下一根开盘执行，同信号只平仓。ATR14 每根重锚，风险基数 5%，VT 1.25，敞口上限 3 倍。各策略内部三币初始等权独立复利，策略之间每月恢复目标权重。手续费和滑点每边分别为 0.05% 与 0.02%，基础资金费为零。日末权益计算回撤，Calmar 为年化除以回撤绝对值。短期年化仅用于比较。未模拟调仓成本、共享保证金、强平和合约取整。已反复使用历史样本，结果不代表未来收益。</section></html>"
(out / "report.html").write_text(html)
with zipfile.ZipFile(out.parent / "squeeze.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in out.iterdir():
        if f.suffix in (".py", ".txt", ".html", ".csv"):
            z.write(f, f.name)
