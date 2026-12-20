# ReAnchor 离线策略研究

新增独立入口 [小额定投与十年目标](small/README.md)，可直接运行 `small`，无需先完成其他参数扫描。

这里归档从日线基线到 C2 仓位管理的六轮实验。脚本只使用历史行情和后端回测模块，不注册实盘策略，不读写执行器数据库。研究基于后端版本 `5e24730`。报告中的部分解读和回归断言与该版引擎及固定日期绑定，修改数据或参数后需重新核对。

## 运行

在仓库根目录使用后端项目的 Python 虚拟环境。已验证 Linux、Python 3.13、pandas 3.1、NumPy 2.5。扫描使用多进程，部分步骤依赖 Linux 的 fork。保留 Python 断言以执行校验。

```bash
backend/.venv/bin/python research/c2/pipeline.py all --download
backend/.venv/bin/python research/c2/pipeline.py check
```

首次跑全套实验时，`--download` 允许从币安公开数据仓库下载 2020–2022 年 USDT 永续小时线，并尝试用日包或更短周期补齐缺口。下载使用 requests。已有完整的 `output/cycle/raw/` 时可去掉该参数。2023 年至 2026 年 10 月使用仓库 `docs/research/data/` 的小时线。SOL 在 2020 年 9 月才有数据，三币全期从 2020 年 11 月 14 日计收益。行情、报告、截图和中间结果均在忽略的 `output/` 下。重复运行会覆盖同名文件。可选的 `check` 需要 Playwright 和 Chromium，检查生成的五份本地 HTML 报告。

可把命令中的 `all` 换成单个阶段。单独运行时需先完成表中的依赖阶段。

| 阶段 | 依赖 | 内容 | 主要输出（相对 output） |
|---|---|---|---|
| baseline | 无 | 2,880 组日线扫描、复核、年度与共享账户模拟 | baseline/annual.csv |
| study | 无 | 八种规则、三个周期，含成本压力场景 | study/report.html |
| blend | study | 455 组初始权重与十段走步验证 | blend/portfolio.html |
| squeeze | 无 | 13,440 组布林规则与 EMA 权重，含同参数收缩对照 | squeeze/report.html |
| cycle | squeeze、早期行情 | 跨周期、盈亏归因、去掉单币对照 | cycle/cycle.html |
| risk | cycle | 1,440 组仓位参数、风险微调、分段抽样 | risk/risk.html |

## 口径与限制

- UTC 收盘信号，下一根开盘成交，同信号默认只平仓。基础成本为单边手续费 0.05%、滑点 0.02%，资金费为零。年度首尾可能不完整。
- C2 为日线 EMA15 回调 30% 与 4 小时布林突破 70% 的月度再平衡组合。每套策略内部 BTC、ETH、SOL 初始等权独立复利。C3 增加收缩过滤。共享保证金、净仓抵消、强平、合约取整与再平衡成本未完整模拟。
- risk 按 cycle 的 C2 交易时序重算数量，额外风险预算只限制新开仓。基准仓位和日末权益与原引擎比较，另以原引擎复核重点配置。风险基数以子账户计算。grid.csv 首列为配置编号，risk、vt、cap 的单位为百分数，收益和回撤为小数。
- Monte Carlo 对已经实现的收益做循环分段抽样，不重新计算模拟路径中的信号。收益区间和模拟频率不能视为未来收益或概率。多轮实验复用了历史数据，不能视为独立样本外检验。
