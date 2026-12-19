import zipfile

import numpy as np
import pandas as pd

from risk import root

g = pd.read_csv(root / "grid.csv", index_col=0)
a = pd.read_csv(root / "fine.csv").sort_values("risk")
c = pd.read_csv(root / "curves.csv", index_col=0, parse_dates=[0])[
    ["564", "852", "1428"]
]
c["27"] = pd.read_csv(root / "risk27.csv", index_col=0).iloc[:, 0].values
c = c[["564", "27", "852", "1428"]]
c.columns = ["2%", "2.7%", "3%", "5%"]
yr = c.groupby(c.index.year).last()
yr = yr / yr.shift(fill_value=10000) - 1
np.testing.assert_allclose((1 + yr).prod(), c.iloc[-1] / 10000)
yr.to_csv(root / "selected_years.csv")
assert len(g) == 1440
html = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>C2 仓位管理研究</title><style>body{font:15px/1.7 system-ui;font-variant-numeric:tabular-nums;background:#f0f5f6;color:#163247;max-width:1140px;margin:20px auto;padding:12px}header,section{background:white;border-radius:14px;margin:14px 0;padding:20px 24px}header{background:#12364a;color:white}small{color:#8ae5c9;letter-spacing:2px}h1,h2{margin:6px 0;font-size:24px}h2{font-size:19px}div{overflow:auto}select{padding:7px;margin:5px}table{border-collapse:collapse;text-align:right;white-space:nowrap;width:100%;font-size:14px}td,th{padding:7px;border-bottom:1px solid #d9e5ea}th{background:#edf4f6}tr:hover{background:#e6f5ee}svg{width:100%;min-width:710px}p{max-width:95ch}</style>
<header><small>REANCHOR / RESEARCH 05　·　2020.11.14 — 2026.10.31</small><h1>同一组信号，仓位大小如何改变结果？</h1>风险基数从 5% 降至 3%，历史最大回撤由 26.21% 降至 17.08%。按 30 天分段抽样，3% 方案仍有 31.99% 的模拟路径回撤超过 20%。</header>
<section><h2>查询 1,440 组仓位配置</h2><p>选项依次为单笔风险基数、VT 目标、单策略开仓杠杆上限、回撤降仓规则和组合初始止损预算。</p>
<select id="risk"></select><select id="vt"></select><select id="lev"></select><select id="ddrule"></select><select id="cap"></select><div id="res"></div>
<p>组合预算在开仓时检查，同方向最多占总预算的 75%。缩量笔数包含完全跳过的交易。历史分段延续持仓和权益，后段从 2025 年元旦开始，不属于独立新数据。</p></section>
<script>
const rows=DATA,keys=['risk','vt','lev','ddrule','cap'],get=k=>document.getElementById(k),pct=v=>(v*100).toFixed(2)+'%';
function draw(){const a=rows.find(r=>keys.every(k=>String(r[k])===get(k).value));get('res').innerHTML='<table><tr><th>区间</th><th>累计</th><th>复合年化</th><th>最大回撤</th><th>最差日</th><th>夏普</th><th>Calmar</th></tr>'+['','fit_','later_'].map((p,i)=>'<tr><td>'+['全期','至 2024 年底','2025 年起'][i]+'</td>'+['total','ann','dd','worst','sharpe','calmar'].map((n,j)=>'<td>'+(j<4?pct(a[p+n]):a[p+n].toFixed(2))+'</td>').join('')+'</tr>').join('')+'</table><p>编号 '+a.id+'　预算缩量 '+a.limited+' 笔　其中跳过 '+a.blocked+' 笔</p>'}
keys.forEach(k=>{let s=get(k);for(let v of new Set(rows.map(r=>r[k]))){let title=k==='ddrule'?({off:'不降仓',mild:'温和降仓',strong:'强降仓'})[v]:k==='lev'?v+'×':k==='vt'?'VT '+v+'%':k==='cap'?(v?'组合 '+v+'%':'无组合限制'):'风险 '+v+'%';s.add(new Option(title,v))}s.value=rows[852][k];s.onchange=draw});draw()
</script>""".replace(
    "DATA", g.rename_axis("id").reset_index().to_json(orient="records")
)


def tab(d):
    return "<div>" + d.to_html(index=False, border=0) + "</div>"


def section(title, body):
    return "<section><h2>" + title + "</h2>" + body + "</section>"


colors = ["#798698", "#087a68", "#3366ae", "#c56b2b"]


def graph(dd):
    h = (
        "　".join(f'<b style="color:{col}">{k}</b>' for k, col in zip(c, colors))
        + '<div><svg viewBox="0 0 1040 265">'
    )
    for j in range(5):
        y = 10 + j * 52
        h += f'<text x="0" y="{y + 6}">{str(-7 * j) + "%" if dd else (4 - j) * 30000}</text><path d="M70 {y}H1020" stroke="#dae3ec"/>'
    for y in range(2021, 2027):
        x = 70 + 950 * c.index.searchsorted(
            pd.Timestamp(str(y) + "-01-01", tz="UTC")
        ) / len(c)
        h += f'<text x="{x}" y="248">{y}</text>'
    for k, col in zip(c, colors):
        v = c[k].values
        y = (
            10 + (1 - v / np.maximum.accumulate(np.r_[1e4, v])[1:]) * 208 / 0.28
            if dd
            else 218 - v * 208 / 120000
        )
        pts = " ".join(f"{70 + 950 * j / len(v):.1f},{u:.1f}" for j, u in enumerate(y))
        h += f'<polyline points="{pts}" stroke="{col}" fill="none" stroke-width="1.7"/>'
    return h + "</svg></div>"


html += section(
    "日末权益 · 初始 10,000 USDT",
    graph(False)
    + tab(yr.map("{:.2%}".format).rename_axis("年度").reset_index())
    + "2020 和 2026 年为部分年度。下方固定比较 VT 125%、杠杆上限 3 倍、不开启额外降仓和组合限额的方案。",
)
html += section("相对历史高点的回撤", graph(True))
a = a[["risk", "ann", "dd", "sharpe", "calmar", "dd95", "over20"]].copy()
a.risk = a.risk.map("{:g}%".format)
for n in a.columns[1:]:
    a[n] = a[n].map(("{:.2f}" if n in ("sharpe", "calmar") else "{:.2%}").format)
a.columns = [
    "风险基数",
    "年化",
    "最大回撤",
    "夏普",
    "Calmar",
    "模拟回撤幅度 P95",
    "模拟回撤超过 20%",
]
html += section("风险基数敏感性 · 30 天分段抽样", tab(a))
html += section(
    "如何解读结果",
    """<p>C2 为日线 EMA15 回调 30% 与 4H 布林突破 70%。EMA 使用 8 根斜率和 3 ATR，布林使用 30 根、3 倍标准差和 1.5 ATR。BTC、ETH、SOL 在各策略内初始等权独立复利。每月恢复策略间权重。风险基数按各子账户权益计算，VT 乘数范围 0.25 至 2.5，0 表示关闭 VT。</p>
<p>按前一日收盘回撤达到 5% / 10% / 15%，温和规则将新单数量调至 85% / 70% / 50%，强规则为 75% / 50% / 25%。预算按持仓初始止损距离占用，同批新单按比例缩量，不追溯减仓。预算用尽时跳过该笔并等到原信号退出后才重新入场。日线退出保守地到当天收盘才释放占用。</p>
<p>使用上一轮固定交易时序，逐笔重算仓位、VT 和组合预算。基础手续费 0.05%、滑点 0.02%，单边收取。压力情景将滑点改为 0.10%，每 8 小时固定资金费 0.01%，多付空收。未计实际调仓成本、强平、净仓抵消及合约取整。日末回撤不覆盖盘中极值。</p>
<p>蒙特卡洛对历史日收益做循环分块有放回抽样，10,000 条路径各与原样本等长，分别用 10、30、90 天块。模拟沿用已经实现的策略收益，不重算新路径下的信号及风控状态。另按退出时间排序，按 5、10、20 笔块模拟连亏。样本经过多轮筛选，频率不代表未来概率。</p>""",
)
(root / "risk.html").write_text(html)
with zipfile.ZipFile(root.parent / "risk.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in root.iterdir():
        if f.suffix in [".html", ".txt", ".csv", ".gz", ".py"]:
            z.write(f, f.name)
