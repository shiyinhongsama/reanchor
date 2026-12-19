import numpy as np
import pandas as pd
from research import names, out, periods

df = pd.read_csv(out / "metrics.csv")
assert (
    len(df) == 384
    and df.groupby(["tf", "strategy", "symbol", "part"]).size().eq(1).all()
)
f = df[df.part == "full"]
np.testing.assert_allclose(
    (1 + f[["2023", "2024", "2025", "2026"]]).prod(axis=1), 1 + f.total
)
assert len(list(out.glob("*_td.csv"))) == 96
ref = f[(f.symbol == "Equal") & (f.tf == "1D") & (f.strategy == "EMA Pullback")].iloc[0]
np.testing.assert_allclose(
    [ref.total, ref.ann, ref.dd, ref.trades],
    [2.268652, 0.381032, -0.286908, 152],
    atol=1e-6,
)
page = """<!DOCTYPE html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReAnchor · 八策略对照</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1260px;padding:28px;background:#f4f6f7;color:#192d3e;font:15px/1.65 system-ui,sans-serif;font-variant-numeric:tabular-nums}header{background:#102d3c;color:white;padding:24px 32px;border-radius:16px}small{letter-spacing:2px;color:#7fe1c7}h1{font-size:26px;margin:6px 0}h2{font-size:18px;margin:10px 0}header p{margin:6px 0;color:#d0e4e8}section{background:white;padding:18px 22px;margin:16px 0;border:1px solid #dee5eb;border-radius:14px}select{padding:9px;border-radius:7px;background:#fff;border:1px solid #c3d1d8;margin:4px;color:inherit}table{border-collapse:collapse;white-space:nowrap;font-size:14px;width:100%;text-align:right}th,td{padding:8px;border-bottom:1px solid #e6eef2}th{color:#516878;background:#f2f6f8;font-weight:500}td:first-child,th:first-child{text-align:left}tbody tr:hover,tr.sel{background:#e5f5f0}tr[data-n]{cursor:pointer}.scroll{overflow:auto}.neg{color:#ad403e}.pos{color:#007761}p,li{max-width:90ch}svg{width:100%;min-width:640px}#legend{color:#096d59;font-weight:600}summary{cursor:pointer;font-weight:600}label{white-space:nowrap}@media(max-width:650px){body{padding:8px}section,header{padding:14px}}
</style>
<header><small>REANCHOR　/　RESEARCH 01　·　2023.03 — 2026.10</small><h1>八种策略，三个周期</h1>
<p>三币等权组合中，日线 EMA 回调的夏普和 Calmar 均居 24 组首位。4 小时版本的年化高 1.26 个百分点，最大回撤却多了 31.57 个百分点。</p></header>
<section><h2>三币等权组合 · 重点结果</h2><div class="scroll"><table id="top"></table></div>
<p>只看截至 2025 年底的 Calmar，日线 EMA 回调也排第一。12 小时 Donchian 在 2026 年前十个月收益最高，但这是看过 24 组验证结果后的排名。该时段在此前研究中已使用过，仍需新数据验证。</p></section>
<section><h2>逐策略查询</h2>
<label>周期 <select id="tf"><option>1D</option><option>12H</option><option>4H</option></select></label>
<label>标的 <select id="sym"><option value="Equal">三币等权</option><option>BTC</option><option>ETH</option><option>SOL</option></select></label>
<label>区间 <select id="part"><option value="full">全期连续回测</option><option value="test">2026 留出期重启</option><option value="train">截至 2025 年底</option><option value="stress">全期成本压力</option></select></label>
<div class="scroll"><table id="main"></table></div>
<p>按累计收益排序。点击策略行查看下方曲线。2023 年从 3 月 2 日起，2026 年截至 10 月 31 日。留出期空仓重启，年度列沿用对应区间内的连续净值。</p>
<div id="legend"></div><div class="scroll"><svg id="chart" viewBox="0 0 1080 275"></svg></div></section>
<section><h2>八组固定规则</h2>
<ul><li>EMA Pullback　EMA15 回踩收回，斜率看 8 根，斜率反向退出。</li>
<li>EMA Trend　EMA20 的 5 根斜率过零入场，反向退出。</li>
<li>Donchian　收盘突破此前 20 根高低点入场，反向突破此前 10 根通道退出。</li>
<li>SuperTrend　中间价与 3 倍 ATR10 形成跟踪带，趋势翻转出入场。</li>
<li>KAMA　效率窗 10，快慢参数 2 和 30，5 根斜率过零入场，反向退出。</li>
<li>Dual SMA　SMA10 与 SMA50 交叉入场，反向退出。</li>
<li>Bollinger　收盘在 20 根均线的 2 倍总体标准差带外入场，越过中轨退出。</li>
<li>TSMOM　30 根收盘动量过零入场，反向退出。</li></ul>
<p>双向交易，仅使用已收盘信号，下一根开盘成交，同一信号只平仓。翻转型策略平仓后须等待新的入场事件。通道与布林使用带外状态。所有长度以对应周期的 K 线根数计，跨周期时实际回看时长也会变化。</p></section>
<section><h2>数据与口径</h2>
<p>ReAnchor 5e24730 · 仓库 BTC、ETH、SOL USDT 永续小时线，UTC 合成。预热 60 天。初始 10,000 USDT，三币各占三分之一，独立复利，不再平衡。单币独立曲线同样从 10,000 开始。组合未模拟实盘共享账户。</p>
<p>风险基数 5%，目标波动率 1.25，滚动 20 根，缩放 0.25 至 2.5，名义杠杆上限 3 倍。初始止损用信号收盘与 3 倍 ATR14，逐根按原版 v1 重锚。期末有仓按收盘平仓。单边手续费 0.05%，单边滑点 0.02%，基础资金费为零。压力场景改为滑点 0.10%，每 8 小时固定资金费 0.01%，多付空收。未模拟合约取整、保证金强平或成交故障。</p>
<p>夏普按 UTC 日收益、零无风险利率、365 天计算。回撤按各周期收盘权益统计，短周期观察更密。Calmar 为复合年化除以最大回撤绝对值。盈亏比为平均盈利额除以平均亏损额绝对值，按已扣成本的逐笔损益计算。留出期从 2026 年元旦空仓开始，保留历史指标，重置权益波动率历史。短期年化不代表全年结果。</p></section>
<script>
const rows=ROWS, curves=CURVES, el=id=>document.getElementById(id),pct=x=>x==null?'—':(x*100).toFixed(2)+'%',num=x=>x==null?'—':x.toFixed(2),cell=x=>'<td class="'+(x<0?'neg':'pos')+'">'+pct(x)+'</td>',head=a=>'<thead><tr>'+a.split(' ').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead>';
let choice='EMA Pullback';
const base=rows.filter(r=>r.symbol=='Equal'&&r.part=='full').sort((a,b)=>b.calmar-a.calmar);
el('top').innerHTML=head('策略 周期 累计 年化 回撤 夏普 Calmar 压力年化 留出收益 留出回撤')+base.map(r=>{
const get=p=>rows.find(x=>x.symbol=='Equal'&&x.tf==r.tf&&x.strategy==r.strategy&&x.part==p);
return '<tr><td>'+r.strategy+'</td><td>'+r.tf+'</td>'+[r.total,r.ann,r.dd].map(cell).join('')+'<td>'+num(r.sharpe)+'</td><td>'+num(r.calmar)+'</td>'+[get('stress').ann,get('test').total,get('test').dd].map(cell).join('')+'</tr>'}).join('');
function draw(){
let tf=el('tf').value,s=el('sym').value,p=el('part').value;
let sub=rows.filter(r=>r.tf==tf&&r.symbol==s&&r.part==p).sort((a,b)=>b.total-a.total);
el('main').innerHTML=head('策略 累计 年化 回撤 夏普 Calmar 笔数 胜率 盈亏比 2023 2024 2025 2026')+sub.map(r=>'<tr data-n="'+r.strategy+'" class="'+(choice==r.strategy?'sel':'')+'"><td>'+r.strategy+'</td>'+[r.total,r.ann,r.dd].map(cell).join('')+'<td>'+num(r.sharpe)+'</td><td>'+num(r.calmar)+'</td><td>'+r.trades+'</td><td>'+pct(r.win)+'</td><td>'+num(r.payoff)+'</td>'+[2023,2024,2025,2026].map(y=>cell(r[y])).join('')+'</tr>').join('');
document.querySelectorAll('tr[data-n]').forEach(t=>t.onclick=()=>{choice=t.dataset.n;draw()});
let g=[choice,'EMA Pullback'].filter((x,i,a)=>a.indexOf(x)==i).map(n=>[10000,...curves[[tf,n,s,p].join('|')]]);
let max=Math.max(...g.flat())*1.04, map=y=>238-220*y/max;
el('legend').innerHTML=choice+'　·　每日权益 USDT'+(g.length>1?'　<span style="color:#82769c">虚线为同周期 EMA 回调</span>':'');
let start=p=='test'?'2026-01-01':'2023-03-02',end=p=='train'?'2025-12-31':'2026-10-31';
el('chart').innerHTML=[0,1,2,3,4].map(i=>{let v=max*i/4,y=map(v);return '<path stroke="#dde6e9" d="M78 '+y+'H1060"/><text x="70" y="'+(y+5)+'" text-anchor="end">'+Math.round(v)+'</text>'}).join('')+g.map((a,i)=>'<polyline fill="none" stroke="'+(i?'#82769c':'#008572')+'" stroke-width="2" stroke-dasharray="'+(i?'6 4':'none')+'" points="'+a.map((v,j)=>(78+982*j/(a.length-1)).toFixed(2)+','+map(v).toFixed(2)).join(' ')+'"/>').join('')+'<text x="78" y="264">'+start+'</text><text x="1060" text-anchor="end" y="264">'+end+'</text>';
}
document.querySelectorAll('select').forEach(x=>x.onchange=draw);draw();
</script></html>"""
import json

curves = {}
for tf in periods.values():
    for i, n in enumerate(names):
        for part in ["train", "test", "full", "stress"]:
            a = (
                pd.read_csv(
                    out / f"{tf}_{i}_{part}_eq.csv", index_col=0, parse_dates=[0]
                )
                .resample("1D")
                .last()
            )
            for s in a:
                curves["|".join([tf, n, s, part])] = a[s].round(2).tolist()
(out / "report.html").write_text(
    page.replace("ROWS", df.to_json(orient="records")).replace(
        "CURVES", json.dumps(curves)
    )
)
