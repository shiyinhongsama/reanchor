import json

import numpy as np
import pandas as pd
from folds import legs
from research import out, periods

grid = pd.read_csv(out / "grid.csv")
res = pd.read_csv(out / "results.csv")
assert len(grid) == 455 and np.allclose(grid.iloc[:, :4].sum(axis=1), 1)
assert np.allclose(
    (1 + res[["2023", "2024", "2025", "2026"]].fillna(0)).prod(axis=1), 1 + res.total
)
labels = {
    "EMA": "纯 EMA",
    "EMA+SMA": "EMA 60 / 双均线 40",
    "EMA+BB": "EMA 60 / 布林 40",
    "EMA+DC": "EMA 60 / 唐奇安 40",
    "Equal": "四策略等权",
    "Core": "EMA 55 / 其余各 15",
    "Light": "EMA 95 / 布林 5",
    "TrainBest": "EMA 45 / 双均线 55",
    "Pair45": "EMA 45 / 双均线 55 *",
    "Rolling": "滚动选权",
    "ReplayWeights": "沿用清仓组权重",
}


def table(part):
    a = res[res.part == part].set_index("name")
    html = "<div><table><tr><th>策略权重 %</th><th>累计</th><th>年化</th><th>最大回撤</th><th>Calmar</th><th>夏普</th><th>2023</th><th>2024</th><th>2025</th><th>2026</th></tr>"
    for k, n in labels.items():
        if k not in a.index:
            continue
        r = a.loc[k]
        html += (
            "<tr><td>"
            + n
            + "</td>"
            + "".join(
                "<td>"
                + (
                    "—"
                    if pd.isna(r[c])
                    else format(r[c], ".2f" if c in ("calmar", "sharpe") else ".2%")
                )
                + "</td>"
                for c in (
                    "total",
                    "annual",
                    "dd",
                    "calmar",
                    "sharpe",
                    "2023",
                    "2024",
                    "2025",
                    "2026",
                )
            )
            + "</tr>"
        )
    return html + "</table></div>"


html = """<!DOCTYPE html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ReAnchor · 组合验证</title>
<style>body{max-width:1140px;margin:24px auto;padding:0 14px;background:#f2f5f6;color:#173149;font:15px/1.7 system-ui;font-variant-numeric:tabular-nums}section,header{background:white;border-radius:14px;margin:16px 0;padding:20px 26px}header{background:#112f42;color:white}small{color:#7dd9c6;letter-spacing:2px}h1,h2{margin:6px 0}h1{font-size:25px}h2{font-size:19px}p{max-width:95ch}div{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px;text-align:right}td,th{padding:8px;border-bottom:1px solid #dee6ec}th{background:#edf4f5}td:first-child,th:first-child{text-align:left}tr:hover{background:#e1f4ed}svg{min-width:720px;width:100%}select{padding:7px;margin:4px;color:inherit}b{color:#007865}</style>
<header><small>REANCHOR　/　RESEARCH 02</small><h1>组合能否同时提高收益、降低回撤？</h1>455 组初始配比中，仅 EMA 搭配 5% 或 10% 布林同时改善了两项指标。增加成本后，两者的年化都低于纯 EMA。双均线主要改善回撤。</header>
<section><h2>自己选配比 · 初始分配后独立复利</h2>顺序为日线 EMA 回调、日线双均线、12 小时布林突破、12 小时唐奇安突破。<br>
<select id="w"></select><select id="period"><option value="full">全期</option><option value="stress">全期压力</option><option value="train">截至 2025 年底</option><option value="test">2026 年前十个月空仓重启</option></select>
<p id="stats"></p><b>所选组合</b>　灰色虚线为纯 EMA，初始 10,000 USDT。横轴为 UTC 日期。<div><svg viewBox="0 0 1000 270" id="plot"></svg></div></section>
<script>
let data=DATA,grid=GRID,el=id=>document.getElementById(id),W=el('w'),P=el('period'),pct=x=>(100*x).toFixed(2)+'%';
grid.forEach((r,i)=>W.add(new Option(r.slice(0,4).map(x=>Math.round(x*100)).join(' / '),i)));W.value=grid.findIndex(r=>r[0]==.45&&r[1]==.55);
function show(){let p=P.value,[dates,values]=data[p],r=grid[W.value],k=4+['train','test','full','stress'].indexOf(p)*5;
el('stats').textContent='累计 '+pct(r[k])+'　年化 '+pct(r[k+1])+'　最大回撤 '+pct(r[k+2])+'　Calmar '+r[k+3].toFixed(2)+'　夏普 '+r[k+4].toFixed(2);
let a=[[10000,...values.map(v=>v[0])],[10000,...values.map(v=>v.reduce((s,x,i)=>s+x*r[i],0))]],high=Math.max(...a.flat())*1.03,sy=x=>235-215*x/high;
el('plot').innerHTML=[0,1,2,3,4].map(i=>'<text x="4" y="'+(sy(high*i/4)+5)+'">'+Math.round(high*i/4)+'</text><path d="M70 '+sy(high*i/4)+'H980" stroke="#e0e9ea"/>').join('')+a.map((v,j)=>'<polyline stroke="'+(j?'#007865':'#8b95a5')+'" stroke-dasharray="'+(j?'none':'5 4')+'" stroke-width="2" fill="none" points="'+v.map((x,i)=>(70+i*910/(v.length-1)).toFixed(2)+','+sy(x).toFixed(2)).join(' ')+'"/>').join('')+'<text x="70" y="260">'+dates[0]+'</text><text x="980" text-anchor="end" y="260">'+dates[1]+'</text>'}
W.onchange=P.onchange=show;show()</script>"""
data = {}
for part in ["full", "stress", "train", "test"]:
    x = pd.concat(
        [
            pd.read_csv(
                out / f"{periods[h]}_{i}_{part}_eq.csv", index_col=0, parse_dates=[0]
            )
            .Equal.resample("1D")
            .last()
            for h, i in legs
        ],
        axis=1,
    )
    np.testing.assert_allclose(
        x.iloc[-1].values @ grid.iloc[:, :4].values.T / 10000 - 1, grid[part + "_total"]
    )
    data[part] = [
        [str(x.index[0].date()), str(x.index[-1].date())],
        x.round(3).values.tolist(),
    ]
html = html.replace("DATA", json.dumps(data)).replace(
    "GRID", grid.to_json(orient="values")
)
html += (
    "<section><h2>全期日收益相关性</h2>"
    + pd.read_csv(out / "correlation.csv", index_col=0).round(3).to_html(border=0)
    + "<p>EMA 与布林相关性 0.487，布林与唐奇安达 0.854。两种突破策略的收益经常同向。相关性不能单独说明组合能否降低回撤。</p></section>"
)
for part, title, desc in [
    (
        "full",
        "全期连续持有",
        "2023-03-02 至 2026-10-31。2023 与 2026 均为部分年份。权重仅在起点设定。EMA 至少 40%，步长 5%，不做空策略。四等权单列为网格外对照。",
    ),
    (
        "test",
        "留出期 · 2026 年 1 至 10 月",
        "单独空仓重启。45/55 在截至 2025 年底的 455 组中 Calmar 最高，全期也是该组合。留出期的回撤改善并未复现。该时段已在此前研究中使用，策略池也经过历史筛选。",
    ),
    (
        "stress",
        "全期成本压力",
        "单边滑点从 0.02% 提至 0.10%，固定资金费率每 8 小时 0.01%，多付空收。",
    ),
    (
        "continuous",
        "十段走步 · 延续历史仓位",
        "2024-05-01 至 2026-10-31。每三个月将策略资金恢复至目标权重，按持续运作的策略净值换算。滚动选权只看此前 12 个月的 Calmar。星号为事后对照，单独展示清仓组权重映射到连续净值的结果。",
    ),
    (
        "walk",
        "十段走步 · 每段清仓重启",
        "相同的训练窗与验证窗，每段都重新从空仓起跑，重置波动率历史，保留指标预热。收益按十段复合。与延续仓位相比，还会重置三币权重。",
    ),
    (
        "quarter_full",
        "全期每三个月调权",
        "按 2、5、8、11 月初调权，保持各策略内部持仓历史。",
    ),
    ("month_full", "全期每月调权", "调权按策略净值比例模拟，未计调权本身的额外摩擦。"),
]:
    html += (
        "<section><h2>"
        + title
        + "</h2><p>"
        + desc
        + "</p>"
        + table(part)
        + "</section>"
    )
html += "<section><h2>研究边界</h2>四套策略依次为 EMA15 回踩与 8 根斜率、SMA10/50 交叉、布林 20 根两倍标准差突破中轨退出、唐奇安 20 根入场与 10 根退出。BTC、ETH、SOL 各占策略初始资金三分之一，各自复利。风险基数 5%，VT 1.25，敞口上限 3 倍，ATR14 三倍逐根重锚，同信号只平仓。单边手续费 0.05%，基础资金费为零。UTC 日末盯市，夏普按日收益及 365 天，Calmar 为复合年化除以最大回撤绝对值。短窗口年化只作统计展示。未模拟共享保证金、合约取整、净仓抵消和强平。历史结果不能证明未来收益。</section></html>"
(out / "portfolio.html").write_text(html)
