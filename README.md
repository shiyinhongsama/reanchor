<div align="center">

# ⚓ ReAnchor

**合约量化交易平台 —— 回测、实盘执行与策略研究的一体化工作台**

基于 Python + FastAPI 的后端，React + TypeScript 的暗色终端风前端。
名字来自策略的签名机制：ATR 重锚止损（[`ReanchorStop`](backend/app/domain/sizing.py)）。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Stage](https://img.shields.io/badge/一期-回测%20%2B%20Gate%20实盘-22d3ee)

</div>

---

## 为什么叫 ReAnchor

趋势跟踪策略最微妙的部分不是入场，而是**止损如何跟随趋势**。
本平台的内置策略以「ATR 重锚」机制为核心：持仓期间按收盘价 ∓ 3×ATR 持续重锚止损线，
斜率同向满 N 根后切换为棘轮锚定——这套规则经过完整的研究回测验证，
并被逐条移植为平台代码（见下文「回测保真」）。

## ✨ 特性

- **事件驱动回测引擎**：信号在已收盘 K 线上产生、下一根开盘成交，盘中用 high/low 保守判定止损，从机制上杜绝前视偏差
- **执行器（Executor）模型**：策略是内置模板，执行器持有参数配置独立运行；资金模式可选固定预算（账面隔离）或账户余额比例（按 Gate 实时权益 × 比例定仓，读取失败退回账面）；bar 收盘触发，普通失败在同一信号周期每 5 分钟补检，含首次执行连续 3 次失败后熔断（只停自己，不拖累其他执行器）
- **回测 / 实盘共用领域逻辑**：同一套信号、仓位公式与 `ReanchorStop`；回测按下一根开盘成交，实盘在收盘偏移后市价执行并按实际成交价/量记账
- **成交流水与绩效统计**：执行器详情展示 round-trip 开平仓记录、真实订单 ID、双边手续费、净盈亏、胜率、盈亏比、平均持仓与多空分组；旧持仓以“接续”标记入账，不反推伪造历史成交
- **Dry-run 优先 + 真实下单可选**：默认全 dry-run；通过顶栏 ⚙ 或环境变量开启实盘总开关并配置 API key 后走 Gate 真实下单——市价 IOC 单、reduce-only 平仓、价格触发止损（先挂新并回读确认，再撤旧）、按实际合约张数计算的单笔名义价值杠杆硬顶拒单
- **实盘保护闭环**：每个 tick 先核对本地与交易所持仓，同合约多个 running 实盘执行器会冲突暂停；开仓请求只发一次，随后回读实际持仓并核对止损委托；平仓须确认空仓且保留首次实际成交记录，止损与平仓支持有限重试。初始保护或持仓重锚失败会立即暂停，暂停竞态与无效数量不会发单；策略不设固定止盈
- **账户与真实持仓**：独立账户页只读展示 Gate USDT 合约权益、可用余额、保证金、未实现盈亏及全部实际持仓；区分正式网/测试网，30 秒自动刷新，不需要开启实盘总开关
- **大盘总览**：恐慌贪婪指数、涨跌家数、按 24h 成交额的热力图，60 秒缓存
- **新闻情绪**：多源 RSS 定时采集（CoinDesk / Cointelegraph / The Block / Decrypt），CryptoBERT 打标多/空/中，24h 半衰期加权情绪分；两级去重，单源失败不阻塞
- **研究工具链**：参数扫描、Walk-Forward 走步验证（OOS 结果自动存档）、定投模拟器（份额法 nav 记账）、成本敏感性网格（费率 × 滑点）
- **终端风工作台**：暗色主题、等宽数字、lightweight-charts 权益曲线、交易明细逐笔可查；信号解释卡展示入场/止损的完整推导
- **多交易所架构**：交易所适配器抽象层，一期接入 Gate.io（ccxt）
- **单用户登录**：密码登录 + HMAC 签名令牌（无状态、7 天有效），`/api/v1` 全端点鉴权

## 🖥 界面

| 回测工作台 | 执行器管理 |
|---|---|
| ![回测工作台](docs/images/backtest.png) | ![执行器管理](docs/images/executors.png) |
| 三品种等权组合回测：权益曲线、指标面板、逐笔交易明细 | 执行器状态机：启停、下次触发、账面权益与持仓一览 |

| 回测对比 | 大盘总览 |
|---|---|
| ![回测对比](docs/images/compare.png) | ![大盘总览](docs/images/market.png) |
| 多次回测存档叠加对比：归一化净值曲线 + 收益/夏普/回撤指标表 | 恐慌贪婪指数 + 涨跌热力图 + CryptoBERT 新闻情绪条与多源新闻流 |

## 🚀 快速开始

```bash
# 后端（Python 3.12+）
cd backend
pip install -r requirements.txt
PYTHONPATH=. uvicorn app.main:app --reload --port 8000
# API 文档: http://localhost:8000/docs

# 前端（Node 20+）
cd frontend
npm install
npm run dev        # http://localhost:3000（/api 已代理到 8000）
```

## 🐳 Docker 部署（推荐）

```bash
cp .env.example .env    # 修改登录密码 TP_ADMIN_PASSWORD 与密钥 TP_SECRET_KEY
docker compose up -d --build
# 访问 http://localhost:8080
```

- 前端 nginx 托管静态产物并把 `/api` 反代到后端，单端口对外
- Docker 构建默认使用清华 PyPI 与 npmmirror；可在 `.env` 通过 `PIP_INDEX_URL`、`NPM_CONFIG_REGISTRY` 覆盖为官方源或内网镜像
- SQLite、K 线缓存、运行时设置与执行器状态持久化在命名卷 `reanchor-data`，重建容器不丢数据
- 默认全 dry-run；真实下单需同时开启实盘总开关并配置 Gate API 凭证，可在顶栏 ⚙ 设置，也可用 `.env` 初始化
- `TP_LIVE_MAX_LEVERAGE` 控制真实开仓的单笔名义价值硬顶（默认 3x）；`TP_NEWS_PROXY` 可配置 RSS / 模型下载代理
- 顶栏 ⚙ 保存到 SQLite 的运行时配置优先于环境变量；修改 `.env` 不会覆盖已经入库的值
- 有 running 执行器或本地持仓时禁止切换实盘总开关、Gate 环境或 API 凭证（接口返回 409）；先暂停全部执行器并处理持仓记录再修改，配置写入与执行器启停在单实例内串行

开发模式（源码热挂载 + Vite dev server）：

```bash
docker compose -f docker-compose.dev.yml up   # 后端 :8000 / 前端 :5173
```

## 🧪 测试与回测保真

```bash
cd backend
PYTHONPATH=. python tests/test_engine_smoke.py      # 引擎冒烟 + 研究基线锚定
PYTHONPATH=. python tests/test_executors.py         # 执行器 CRUD / 状态机
PYTHONPATH=. python tests/test_live_runner.py       # 实盘调度 / 熔断 / 记账
PYTHONPATH=. python tests/test_executor_trades.py   # 成交流水 / 费用 / 绩效统计
PYTHONPATH=. python tests/test_sweep.py             # 参数扫描（网格展开 / 共享 K 线）
PYTHONPATH=. python tests/test_walkforward.py       # Walk-Forward 走步验证
PYTHONPATH=. python tests/test_dca.py               # 定投模拟（份额法 nav）
PYTHONPATH=. python tests/test_costsens.py          # 成本敏感性网格
PYTHONPATH=. python tests/test_market.py            # 大盘总览（FNG / 热力图）
PYTHONPATH=. python tests/test_news.py              # 新闻采集 / 去重 / 情绪聚合
PYTHONPATH=. python tests/test_real_orders.py       # 真实下单安全闸（FakeEx，零网络）
PYTHONPATH=. python tests/test_execution_protection.py # 持仓回读 / 止损重试 / 平仓确认
PYTHONPATH=. python tests/test_live_safety.py       # 持仓冲突 / 暂停竞态 / 故障注入
PYTHONPATH=. python tests/test_settings.py          # 运行时设置（凭证脱敏 / DB 覆盖 env）
PYTHONPATH=. python tests/test_account.py           # 账户权益口径 / 全持仓映射 / 只读安全
PYTHONPATH=. python tests/test_auth.py              # 登录令牌 / 中间件
PYTHONPATH=. python tests/test_protection_watch.py  # Gate 小数张与只读巡检
PYTHONPATH=. python tests/test_trading_correctness.py # 反手、费用、时间边界、因果性
# …共 26 组，见 tests/ 目录
```

回测默认跟随实盘，反向信号只平仓，等待下一次独立入场信号。选择「允许反手 · 研究」可对照旧规则。资金费默认 0，可填固定 bp/8h。旧存档不重算。详见[交易正确性审计与复现方法](docs/trading-correctness.md)。

研究反手模式**锚定研究基线**（BTC 日线 EMA20／K8，5% 风险 + VT 25%），防止移植漂移
（完整研究过程见 [docs/EMA_Slope_Trend_Strategy_Paper.pdf](docs/EMA_Slope_Trend_Strategy_Paper.pdf)）：

| 策略变体 | 研究基准年化 | 容差 |
|---|---|---|
| v1 每根重锚 | +24.9% | ±3pp |
| v2 满 3 根棘轮重锚 | +25.3% | ±3pp |

任何对信号、仓位或止损逻辑的意外改动都会让测试直接变红。研究测试显式固定 EMA20／K8，不受新执行器默认值影响。

## 📦 内置策略

**EMA 回调版 v1**（`ema_pullback_v1`）：回踩 EMA 收回后顺斜率方向入场，斜率翻转出场，3×ATR 重锚止损。

**EMA 趋势版 v1**（`ema_trend_v1`）：纯趋势跟踪，斜率方向持仓、斜率反转离场，同一套重锚止损。

均线族支持 `ema / sma / wma / dema / tema`（见 [`strategies/ma.py`](backend/app/strategies/ma.py)），回测工作台可一键套用研究验证过的参数模板。

回调版新执行器默认采用走步验证更稳的 EMA15／K8、VT 1.25；已有执行器参数不会被改写，趋势版仍保留自己的默认参数。

| 回调版参数 | 新执行器默认 | 范围 | 说明 |
|---|---|---|---|
| `ema_n` | 15 | 5–200 | 均线周期 |
| `slope_k` | 8 | 2–50 | 斜率回溯窗口 |
| `atr_n` | 14 | 5–50 | ATR 周期 |
| `atr_mult` | 3.0 | 1.0–8.0 | 止损 ATR 倍数 |
| `reanchor_min_bars` | 1 | 1–10 | 重锚模式：1=v1 每根重锚；≥2=v2 同向满 N 根棘轮锚定 |

新策略实现 `prepare / entry_signal / exit_signal / on_bar` 四个方法即可接入回测与实盘（见 [`domain/strategy.py`](backend/app/domain/strategy.py)）。

## 🗂 目录结构

```
reanchor/
├── backend/                # FastAPI 后端
│   ├── app/
│   │   ├── api/v1/         # REST 路由（回测 / 执行器 / 策略 / 行情）
│   │   ├── core/           # 配置与安全
│   │   ├── domain/         # 策略接口、仓位管理、ReanchorStop（纯逻辑，无 IO）
│   │   ├── services/       # 回测引擎、执行器调度、实盘 runner
│   │   ├── strategies/     # 内置策略
│   │   └── infrastructure/ # 交易所适配器（Gate.io/ccxt）、SQLite 持久化
│   └── tests/
├── frontend/               # React + Vite + shadcn/ui（回测工作台 + 执行器管理）
├── docs/                   # 技术设计文档（Mermaid 架构/时序图）+ 策略研究论文（PDF）
│   └── research/           # 研究归档：论文数字的可复现脚本与数据
└── docker-compose.yml
```

详细架构、数据流与时序图见 **[docs/technical-design.md](docs/technical-design.md)**。

## ⚙️ 配置

后端通过环境变量配置（`TP_` 前缀）。**也可以在顶栏 ⚙ 设置菜单直接配置**：Gate API 凭证（脱敏回显、secret 只写不读、留空保留原值）、测试网开关、连接测试、实盘总开关（二次确认）——存本地 SQLite，保存即生效，无需重启；DB 中的值优先于下表的环境变量。

| 变量 | 默认 | 说明 |
|---|---|---|
| `TP_LIVE_ENABLED` | `false` | 实盘总开关；关闭时所有订单 dry-run |
| `TP_LIVE_MAX_LEVERAGE` | `3.0` | 真实开仓的单笔名义价值硬顶：账户权益 × 此值；与执行器自身 `max_leverage` 同时约束 |
| `TP_GATE_API_KEY` / `TP_GATE_API_SECRET` | 空 | Gate.io API 凭证 |
| `TP_GATE_SANDBOX` | `false` | 使用 Gate 测试网 |
| `TP_ADMIN_PASSWORD` | `reanchor` | 登录密码（单用户模式，部署务必修改） |
| `TP_SECRET_KEY` | 开发默认值 | 令牌签名密钥（修改后旧令牌全部失效） |
| `TP_TOKEN_TTL_HOURS` | `168` | 登录令牌有效期（小时） |
| `TP_NEWS_PROXY` | 空 | 新闻 RSS / 模型下载代理（如 `http://127.0.0.1:7897`），直连失败时自动回退；容器内访问宿主机代理通常用 `host.docker.internal` |

> 运行时保存的 Gate secret 以明文存于 SQLite，接口不会回显。请保护主机与 `reanchor-data` 数据卷；公网部署还应配置 HTTPS、IP 白名单，并关闭 API key 的提现权限。

## 💰 资金与复利口径

- **固定预算 `fixed`**：预算是初始账面资金；平仓盈亏和手续费计入账面现金，下次按「现金 + 浮盈」定仓，因此会在交易之间自动复利。
- **账户比例 `account_pct`**：新开仓按「Gate 账户实时权益 × `equity_pct`」定仓；账户权益包含全账户已实现盈亏和浮盈，不再叠加本执行器浮盈。读取失败时退回账面权益。
- **不在持仓中自动加仓**：浮盈只会影响后续新开仓；ATR 重锚只调整止损。最终数量仍受 ATR 止损距离、VT 系数和杠杆上限约束。
- **多执行器共享账户**：账户比例包含手动交易和其他执行器的盈亏；当前没有跨执行器汇总风险硬顶，建议各执行器比例合计不超过 100%，并预留强平缓冲。
- **停止与永久删除分离**：停止仅标记 `stopped` 并保留历史；仅已停止的执行器可永久删除，且会清理本地配置、信号、成交流水与权益快照。两种操作都不会平仓或撤单，真实持仓和止损委托需在 Gate 核对处理。

### 如何核对实盘持仓

执行器详情每分钟展示最近一次 Gate 巡检。先核对交易所保证金模式、杠杆、名义价值与初始保证金，再看仓位占账户权益和定仓权益的比例。策略敞口上限只约束定仓名义价值，平台不会修改 Gate 杠杆。新开仓的计算过程保存在持仓和开仓信号流水中，历史仓位保留原始记录。

对允许小数张的合约，开仓按最小步长向下取整，信号平仓按交易所实际持仓张数提交。单向模式使用 Gate 原生持仓止损，按最新成交价触发，只减仓、市价平掉该方向的全部持仓。策略没有固定止盈。巡检要求单张委托覆盖完整持仓且触发价与本地一致，分拆的保护单不会合并计算。

新开仓和 ATR 重锚会记录交易所止损 ID。重锚先验证新单，再按执行器记录的旧 ID、合约、方向和原触发价核对撤单。升级不主动迁移历史条件单，未记录归属的旧单可能在重锚后继续生效，请核查 Gate 的条件委托。

只读巡检覆盖仍有本地持仓的执行器，包括暂停及停止状态。巡检失败、持仓不符或超过 150 秒未更新时，不能据此确认保护有效。请在 Gate 核对实际持仓和条件单。告警显示在执行器页面和服务日志中，巡检不会自动补单、平仓或暂停执行器。

实盘上线与最小资金联调步骤见 **[实盘操作手册](docs/实盘操作手册.md)**。

## 🗺 Roadmap

- [x] 一期：回测引擎 + 执行器 + 终端风工作台（dry-run + Gate 真实下单）
- [x] 研究工具链：参数扫描、Walk-Forward、定投模拟、成本敏感性
- [x] 大盘总览：FNG 恐慌贪婪 + 成交额热力图
- [x] 新闻情绪：多源 RSS 采集 + CryptoBERT 打标 + 时间衰减聚合
- [x] 新闻情绪接入执行器预警（与 FNG 双指标联动）
- [x] 真实下单（Gate.io 合约：总开关 + API key + 杠杆硬顶 + reduce-only 平仓）
- [ ] 二期：AI Agent 交易助手（对话式策略分析、监控与调参建议）
- [ ] 跨执行器组合层净值与总风险预算

## ⚠️ 免责声明

本项目仅用于量化研究与教育目的。加密货币合约交易具有极高风险，
回测表现不代表未来收益，使用本项目进行实盘交易的一切后果由使用者自行承担。
