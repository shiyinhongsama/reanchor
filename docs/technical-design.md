# 技术设计文档：ReAnchor 合约量化交易平台

> 版本 0.6（一期实盘链路）· 2026-11
> 范围：一期 = 回测 + 实盘执行；二期 = AI Agent 交易助手
> v0.2 变更：K 线周期最小支持到 1min；交易所适配层改为 Gate.io 优先，基于 ccxt 实现统一接口
> v0.3 变更：项目定名 ReAnchor；重锚止损支持 v1/v2 双模式（`reanchor_min_bars`）；研究论文归档至 docs/
> v0.4 变更：Gate 真实下单、运行时设置菜单、账户权益比例定仓、SQLite K 线缓存与最小资金实网联调
> v0.5 变更：真实开仓/平仓增加持仓回读，止损委托增加生效回读与有限重试，初始保护失败紧急平仓并立即暂停
> v0.6 变更：新增账户与全持仓只读视图；修正 Gate 账户权益为 total + unrealised_pnl（total 本身不含浮盈）
>
> 研究依据：内置策略的完整研究过程（信号定义、参数扫描、跨品种验证、风险缩放、
> ATR 重锚 v0/v1/v2 对比）见 **[EMA_Slope_Trend_Strategy_Paper.pdf](EMA_Slope_Trend_Strategy_Paper.pdf)**，
> 本文档中的执行语义均与该论文的回测口径一一对应。

---

## 1. 设计目标与非目标

**目标**
1. 回测与实盘**共用同一份策略代码、仓位公式与止损状态机**：信号只读已收盘 K 线；回测在下一根开盘成交，实盘在收盘安全偏移后以市价执行并记录实际成交价/量，明确保留这一执行差异；
2. 策略可插拔：实现 4 个方法即可接入回测、实盘与参数扫描；
3. 实盘默认安全：dry-run 默认、实盘总开关默认关闭、真实开仓受单笔名义价值杠杆硬顶（默认 3x）；逐仓与杠杆档位需在 Gate 账户端核对，当前 Adapter 不主动修改账户模式；
4. 二期 AI Agent 以只读工具起步（查询/解释/监控），写操作（下单/改参数）必须人工确认。

**非目标（一期）**
- 多用户与权限体系（单用户自用）；
- 高频/tick 级策略（引擎按 bar 驱动，最低 1min 周期；1min 已是平台能力下限，不代表已验证策略可下放到该周期）；
- 多交易所**并行接入**（适配层一期即按多交易所统一接口设计，但只实装 Gate.io USDT-M 永续）。

## 2. 总体架构

```mermaid
flowchart TB
    subgraph FE["前端 React + Vite + TS"]
        BT_UI["回测工作台<br/>参数表单 / 净值曲线 / 交易明细"]
        LV_UI["实盘监控<br/>执行器 / 持仓 / 信号"]
        AG_UI["AI 助手面板（二期）"]
    end

    subgraph BE["后端 FastAPI"]
        API["api/v1 路由层<br/>backtests / live / strategies / agent*"]
        subgraph DOMAIN["domain（纯逻辑，无 IO）"]
            STRAT["Strategy 协议"]
            SIZING["仓位与止损<br/>风险分数 / VT / 重锚止损(v1/v2)"]
        end
        subgraph SVC["services"]
            ENGINE["回测引擎<br/>事件驱动逐 bar"]
            RUNNER["任务运行器<br/>一期内存 / 二期 Celery"]
            EXEC["实盘执行器<br/>收盘后信号循环"]
        end
        subgraph INFRA["infrastructure"]
            EX["ExchangeAdapter 统一接口<br/>ccxt 实现（一期 Gate.io）"]
            DB["SQLAlchemy + SQLite/Postgres"]
            BUS["事件总线（二期）"]
        end
        STRATS["strategies/<br/>ema_pullback_v1 ..."]
    end

    GATEIO["Gate.io USDT-M 永续<br/>数据仓库 + REST/WS"]
    LLM["LLM 服务（二期）"]

    BT_UI --> API
    LV_UI --> API
    AG_UI -.-> API
    API --> RUNNER --> ENGINE --> DOMAIN
    API --> EXEC["实盘执行器"] 
    EXEC --> DOMAIN
    DOMAIN --> STRATS
    ENGINE --> INFRA
    EXEC --> INFRA
    EX --> GATEIO
    AG_UI -.-> LLM
```

关键约束：**回测引擎与实盘执行器都只依赖 `domain` 层**，策略不知道自己跑在回测还是实盘里——这保证研究验证过的行为在线上逐字重现。

## 3. 后端分层与模块职责

```
backend/app/
├── api/v1/            # 只做参数校验与响应组装，无业务逻辑
├── core/              # Settings（TP_ 前缀环境变量）
├── domain/            # 纯逻辑：Strategy 协议、SizingConfig、ReanchorStop
├── strategies/        # 策略实现（prepare / entry_signal / exit_signal / on_bar）
├── services/          # BacktestEngine / BacktestRunner / LiveExecutor
└── infrastructure/    # ExchangeAdapter 统一接口 + ccxt 实现（Gate.io）、持久化、事件总线
```

### 3.0 交易所适配层（infrastructure/exchange/ccxt_gate.py）

平台定义自己的最小统一接口（Port），底层用 **ccxt.async_support** 实现（Adapter），避免业务层直接依赖交易所 API：

```python
class ExchangeAdapter(Protocol):
    async def klines(self, symbol, timeframe, since_ms, until_ms) -> DataFrame  # UTC OHLCV
    async def place_order(self, symbol, side, qty, *, dry_run=True) -> dict
    async def set_stop(self, symbol, stop_px, *, dry_run=True) -> dict
    async def get_position(self, symbol) -> dict | None
    async def get_equity(self) -> float
    async def close(self) -> None
```

- 一期实现 `CcxtGateAdapter`（ccxt 的 `gate` 交易所 id，合约用 `defaultType: "swap"`）；
- 行情、账户、持仓和订单均通过 ccxt 暴露的 Gate 裸公共/私有方法访问，绕开高级接口隐式 `load_markets` 全量拉取导致的超时；鉴权、签名和限频仍由 ccxt 负责；
- 真实开仓是 `price=0 + IOC` 市价单，平仓按交易所实际持仓发送 reduce-only 单；止损是价格触发委托，重锚时先挂新并回读确认，再撤旧；Gate 的合约张数通过单合约公共接口的 `quanto_multiplier` 与币数互换；
- 接入新交易所需要新增同接口 Adapter，并单独处理合约乘子、持仓方向和止损委托语义，**不是仅修改 ccxt 交易所 id**。

**K 线周期支持**：`1m 5m 15m 30m 1h 2h 4h 6h 8h 12h 1d 2d 1w`。交易所原生支持的周期直接拉取（Gate.io 支持 1m–1d），非原生周期（如 2d）由适配层从最近的原生小周期重采样——重采样逻辑在适配层内完成，回测引擎拿到的永远是目标周期的完整 K 线。注意 1m 长区间数据量大（3 年 ≈ 160 万根）。

**K 线本地缓存**：按 `(symbol, timeframe, open_time)` 存入 SQLite；命中历史段后只补拉尾部增量，仅将已收盘 bar 入库，尾部 2 根每次回拉校验并按主键覆盖。缓存读写异常降级为交易所直拉，不中断回测或执行器；一期不主动修复区间内部的历史空洞。

### 3.1 策略与执行器（核心概念模型）

**策略（Strategy）是内置的无状态模板，执行器（Executor）是用户从策略创建的运行时实例**：

```
策略模板（代码内置，注册表管理）
  │  定义：信号逻辑 + 参数 schema + 默认值
  ▼  用户实例化：选策略 → 填参数 → 绑品种/资金
执行器 Executor（持久化，平台核心实体）
  │  持有：strategy_name、params（覆盖默认值）、symbol、timeframe、
  │        equity_budget、equity_mode / equity_pct、risk_frac、vol_target、
  │        max_leverage、status、state（现金 / 持仓 / 熔断计数）
  ▼  生命周期：created → running ⇄ paused → stopped（停止不自动平仓）
回测 = 执行器配置的一次性运行（不建持久实体，用完即弃）
实盘 = 执行器的持续运行（持仓、止损、权益都挂在执行器名下）
```

这样设计的好处：同一个策略可以实例化出"BTC 保守版（风险 2%）"和"ETH 进取版（风险 5%）"两个执行器，参数互不影响；回测与实盘共用"执行器配置"这一概念，回测参数就是未来实盘执行器的参数，从研究到上线没有第二次翻译。

### 3.2 策略协议（domain/strategy.py）

```python
class Strategy(Protocol):
    name: str
    def prepare(self, bars, params) -> DataFrame          # 指标预计算（无未来函数）
    def entry_signal(self, bars, t, params) -> int        # 用 t-1 判定，返回 ±1/0
    def exit_signal(self, bars, t, pos_side, params) -> bool
    def on_bar(self, ctx) -> None                          # 实盘钩子
```

**防前视纪律写入协议**：`entry_signal(bars, t)` 的契约是"只能读 `bars.iloc[:t]`"。引擎在 bar t 开盘价成交，信号全部来自 t-1。代码评审时任何 `iloc[t]` 出现在信号函数里都是拒绝项。

### 3.3 仓位与止损（domain/sizing.py）

与验证研究的规则逐条对应：

```
risk = equity × risk_frac × vt_scalar          # vt_scalar = clamp(VT/σ_20bars, 0.25, 2.5)
qty  = min(risk / (atr_mult×ATR14), equity × max_leverage / price)
止损 = ReanchorStop：ATR 重锚，两种模式由 reanchor_min_bars 选择
```

定仓权益与复利：`fixed` 模式用「账面现金 + 本执行器浮盈」，平仓盈亏和手续费进入下一次定仓；`account_pct` 模式用「Gate 账户实时权益 × `equity_pct`」，账户权益已含全账户浮盈，不重复叠加。两种模式都只在后续新开仓时复投，不因浮盈自动给已有仓位加仓。真实开仓另受账户权益 × `TP_LIVE_MAX_LEVERAGE` 的单笔名义价值硬顶。

**重锚止损双模式**（`ReanchorStop`，由回测引擎与实盘 runner 共享）：

- **v1（`reanchor_min_bars=1`，默认）**：每根收盘以 收盘 ∓ mult×ATR 重新锚定，
  多头 `max(初始止损, close−dist)`、空头镜像。是「重锚」而非棘轮——回撤后锚点会随新收盘回落；
- **v2（`reanchor_min_bars≥2`）**：斜率与持仓同向连续满 N 根前做峰值跟踪棘轮，
  满 N 根后多头取 `max(stop, close−dist, peak−dist)`、空头取 `min(stop, close+dist)`，
  全程棘轮只进不退。入场即计 1 根同向（入场信号本身要求斜率同向），与研究脚本计数对齐。
  注意多头含峰值锚项、空头不含——这是研究脚本的原样行为，平台如实复刻。

冒烟测试 `tests/test_engine_smoke.py` 同时锚定两条研究基线（BTC 日线：v1 年化 +24.9%±3pp、
v2 年化 +25.3%±3pp），任何信号/仓位/止损逻辑的意外改动都会直接变红。

## 4. 核心流程时序

### 4.1 回测任务

```mermaid
sequenceDiagram
    participant U as 前端
    participant API as FastAPI
    participant R as BacktestRunner
    participant E as BacktestEngine
    participant EX as CcxtGateAdapter

    U->>API: POST /api/v1/backtests {strategy, symbols, timeframe, params...}
    API->>R: submit() 生成 job_id
    API-->>U: 202 {job_id, status: pending}
    R->>EX: klines(symbol, timeframe, start, end)
    Note over R,EX: 原生周期直接拉取；非原生周期（如 2d）<br/>适配层内部从原生小周期重采样
    EX-->>R: DataFrame
    R->>E: run(bars)（逐 bar：出场判定→开仓→盘中止损→重锚）
    E-->>R: BacktestResult(equity, trades, metrics)
    R->>R: 多品种等权合成组合净值
    U->>API: GET /backtests/{id}/result（轮询）
    API-->>U: per_symbol + portfolio 指标
    U->>API: GET /backtests/{id}/equity | /trades
```

### 4.2 实盘执行循环（一期：按周期收盘后触发）

实盘不需要实时撮合——**在每根 K 线收盘后触发一次信号循环**，与策略周期匹配。安全偏移为周期的 1%，夹在 5～300 秒：1min 在收盘后 5 秒触发，1d 在每日 00:05 UTC 触发。信号只读已收盘 K 线，真实单按市价成交，因此实际成交价与回测的下一根开盘价可能有滑点差异。

```mermaid
sequenceDiagram
    participant S as APScheduler IntervalTrigger
    participant L as live_runner.tick
    participant ST as 策略 + ReanchorStop
    participant EX as CcxtGateAdapter
    participant DB as SQLite 状态/快照/流水

    loop 每个 status=running 的执行器
        S->>L: bar 收盘 + 安全偏移
        L->>EX: 拉取最新 K 线；account_pct 时读取账户实时权益
        L->>ST: 只用已收盘 bar 计算 exit / entry / ATR / slope
        alt 有持仓且斜率翻转
            L->>EX: reduce-only 市价平仓（以交易所实际持仓为准）
            EX-->>L: 回读持仓，确认空仓后才清本地仓位
        else 有持仓且继续持有
            L->>ST: ReanchorStop.update(收盘, ATR, 斜率同向)
            L->>EX: 止损价变化时先挂新并回读确认，再撤旧并回读 id/触发价
        else 空仓且有入场信号
            L->>L: position_size(定仓权益, ATR, VT, max_leverage)
            L->>EX: 市价开仓（仅提交一次）
            EX-->>L: 回读实际持仓方向/数量/开仓价
            L->>EX: 挂初始止损并回读确认
            opt 持仓或初始止损未确认
                L->>EX: 紧急 reduce-only 平仓并确认空仓
                L->>DB: protection_error，执行器立即 paused
            end
        end
        L->>DB: 保存现金/持仓、权益快照与信号解释流水
    end
```

调度实现：每个 running 执行器注册独立 `IntervalTrigger`，起点对齐下一根收盘加偏移；进程重启时从 DB 恢复 running 执行器。普通错误在同一已收盘信号周期登记一次性 `DateTrigger` 补检，每 300 秒一次，含首次执行连续 3 次失败后只暂停当前执行器并写入 `circuit_break` 流水。补检复用 `tick` 完整状态机，重新计算信号并执行持仓预检；主任务与补检共用执行器级锁，重启只恢复当前周期的持久化 retry，正常无信号、跨周期、人工暂停均不追单。每个 Adapter 实例开启 ccxt rate limiter，但当前没有跨实例的全局限频器；真实持仓或初始保护状态不确定时不等待三次，立即写入 `protection_error` 并暂停，防止下一 tick 重复开仓。

安全闸：运行时设置（SQLite）优先于环境变量；实盘总开关关闭时所有订单强制 dry_run。有 running 执行器或任何本地持仓时禁止实际切换 live/sandbox/API 凭证，接口返回 409；配置写入与执行器启停共用进程内 `config_transition_lock`，消除启动竞态（多副本仍需禁止）。真实开仓要求已配置 API key，且按实际合约张数计算的单笔名义价值不得超过正权益 × `TP_LIVE_MAX_LEVERAGE`（默认 3x）；执行器自身 `max_leverage` 另在定仓时约束。开仓请求只发一次，持仓核对、初始/重锚止损和平仓确认均最多尝试 3 次；止损回读必须匹配新委托 id 与触发价。初始保护失败会尝试紧急平仓；若紧急平仓也未确认，错误会明确要求人工检查 Gate。策略不设置固定止盈。手动暂停、停止或永久删除执行器都**不会自动平仓或撤销交易所已有委托**；停止保留历史，仅 stopped 可永久删除，永久删除会清理本地配置、信号与权益快照。当前没有跨执行器汇总杠杆硬顶，账户比例模式需由用户控制比例总额。

### 4.3 二期：AI Agent 交易助手

```mermaid
sequenceDiagram
    participant U as 用户
    participant AG as Agent 服务
    participant TOOLS as 只读工具集
    participant BE as 后端 API

    U->>AG: "ETH 执行器这周为什么亏？"
    AG->>TOOLS: get_trades / get_equity / get_signals
    TOOLS->>BE: 查询
    BE-->>TOOLS: 数据
    TOOLS-->>AG: 结构化结果
    AG-->>U: 归因解释（引用具体交易与信号日数据）

    U->>AG: "把 BTC 风险降到 2%"
    AG-->>U: ⚠️ 写操作需确认：参数变更单 {risk_frac: 0.02}
    U->>AG: 确认
    AG->>BE: POST /live/config（带确认令牌）
```

二期的架构要点：Agent 的工具集复用一期 API；**读操作自由，写操作出确认单**——与实盘安全闸同一套哲学。

## 5. 数据模型（一期最小集）

```mermaid
erDiagram
    BACKTEST_JOB ||--o{ BACKTEST_TRADE : produces
    BACKTEST_JOB ||--o{ EQUITY_POINT : has
    EXECUTOR ||--o{ LIVE_POSITION : holds
    EXECUTOR ||--o{ LIVE_ORDER : places
    STRATEGY_TEMPLATE ||--o{ EXECUTOR : instantiates

    STRATEGY_TEMPLATE {
        string name PK
        string version
        json params_schema
        json defaults
    }
    EXECUTOR {
        string id PK
        string strategy_name FK
        string symbol
        string timeframe
        json params
        float equity_budget "初始账面资金"
        string equity_mode "fixed/account_pct"
        float equity_pct "账户权益使用比例"
        float risk_frac
        float vol_target
        float max_leverage
        string status
        json state "现金/持仓/熔断计数"
        datetime created_at
    }
    BACKTEST_JOB {
        string job_id PK
        string strategy
        json params
        string status
        datetime created_at
        datetime finished_at
    }
    LIVE_POSITION {
        string executor_id PK
        string symbol
        int side
        float qty
        float entry_px
        float entry_stop
        float current_stop
    }
    NEWS {
        string id PK "url sha1 前16位"
        string title_hash "跨源去重"
        string source
        string title
        string url
        string sentiment "bullish/bearish/neutral"
        float score "±置信度，neutral为0"
        datetime published_at
    }
```

执行器的权益核算：单用户单交易所账户下，多个执行器共享一个 Gate.io 合约账户。每个执行器按自己的初始预算记录现金、持仓和权益快照；这只是**账面隔离**，不是交易所层面的资金隔离。

资金模式（`equity_mode`）：`fixed` 使用「账面现金 + 本执行器浮盈」定仓；`account_pct` 使用「账户实时权益 × `equity_pct`」（账户权益已含全账户浮盈，不再叠加本执行器浮盈；读取失败退回账面口径，不阻塞信号）。两种模式的权益快照仍统一按执行器账面口径记录。真实开仓只有**单笔**名义价值 ≤ 当前账户权益 × `TP_LIVE_MAX_LEVERAGE` 的硬顶，不保证多执行器合计风险敞口低于某个全局上限；账户比例合计建议 ≤100% 并预留强平缓冲。

一期使用 SQLite（`TP_DATABASE_URL`）。`executors` 后加的 `equity_mode / equity_pct` 列由 `init_db` 通过 PRAGMA 检查与幂等 ALTER TABLE 完成轻量迁移；Postgres 目前只是连接串层面的备选，正式切换前需验证轻量迁移和 SQL 方言。

## 6. API 一览（一期）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/backtests` | 提交回测（异步任务） |
| GET | `/api/v1/backtests/{id}` | 任务状态 |
| GET | `/api/v1/backtests/{id}/result` | 指标汇总（分品种 + 组合） |
| GET | `/api/v1/backtests/{id}/equity` | 净值曲线 |
| GET | `/api/v1/backtests/{id}/trades` | 交易明细 |
| GET | `/api/v1/strategies` | 策略模板列表与参数 schema |
| POST | `/api/v1/executors` | 从策略模板创建执行器（含资金模式、风险、VT 与杠杆参数） |
| GET | `/api/v1/executors` | 执行器列表（含持仓与权益快照） |
| PATCH | `/api/v1/executors/{id}` | 改参数 / 启停（running ⇄ paused；不自动平仓） |
| DELETE | `/api/v1/executors/{id}` | 仅标记 stopped 并摘除调度（需显式 confirm；不自动平仓/撤单） |
| DELETE | `/api/v1/executors/{id}/permanent` | 仅 stopped 可永久删除；清理本地配置、信号与权益快照（需显式 confirm；不触碰交易所） |
| GET | `/api/v1/executors/{id}/signals` | 该执行器最近信号流水 |
| GET | `/api/v1/live/status` | 实盘总状态 |
| GET | `/api/v1/live/account` | Gate USDT 合约账户与全部实际持仓（只读；未配置返回 configured=false，查询失败返回脱敏 502） |
| POST | `/api/v1/live/orders` | 手动下单（默认 dry_run） |
| POST | `/api/v1/backtests/sweep` | 参数扫描（网格 ≤24 组，共享 K 线） |
| POST | `/api/v1/backtests/walkforward` | Walk-Forward 走步验证（OOS 自动存档） |
| GET | `/api/v1/market/overview` | 大盘总览（FNG + 涨跌家数 + 热力图，60s 缓存） |
| GET | `/api/v1/market/env` | 双指标环境快照（FNG × 新闻情绪，极端预警 + 同向共振） |
| GET | `/api/v1/news` | 新闻流（可按小时窗过滤） |
| GET | `/api/v1/news/sentiment` | 新闻情绪聚合（半衰期 12h 时间衰减加权） |
| POST | `/api/v1/news/collect` | 手动触发一轮采集 |
| GET | `/api/v1/settings/exchange` | 交易所配置脱敏视图（secret 永不回显） |
| PUT | `/api/v1/settings/exchange` | 保存凭证（DB 覆盖 env，免重启；secret 留空保留原值） |
| POST | `/api/v1/settings/exchange/test` | 连接测试（读合约账户权益，不落单） |
| POST | `/api/v1/settings/live` | 实盘总开关（运行时生效，前端二次确认） |

## 7. 关键决策记录

| # | 决策 | 理由 |
|---|---|---|
| 1 | 回测与实盘共用 domain 层 | 研究阶段的最大风险是回测/实盘行为漂移，架构上强制同源 |
| 2 | 信号只用已收盘 K 线；回测按下一根开盘价，实盘按收盘偏移后的实际市价成交 | 防前视偏差；回测口径已验证，实盘单独记录成交差异，不把两种成交价混为一谈 |
| 3 | 实盘按"K 线收盘后触发"而非实时流 | 与策略周期匹配，从 1min 到 1d 同一套机制；二期再评估 WebSocket |
| 4 | dry_run 默认 + 总开关 + 杠杆硬顶 | 实盘错误的代价不对称，宁可麻烦不可裸奔 |
| 5 | 策略参数集中到 StrategyParams | 平台扫描/滚动起点检验等研究流程可以直接在平台上复现 |
| 6 | 一期内存任务表，接口按 Celery 可替换设计 | 单机自用足够；asyncio.create_task 已是异步边界 |
| 7 | 交易所层：自定义最小接口 + ccxt.async_support 实现，一期只实装 Gate.io | 统一接口由我们定义（防厂商锁定），传输/鉴权/限频交给 ccxt（不重写轮子）；ccxt 的交易所差异被隔离在适配层内 |
| 8 | K 线周期最小 1min，原生周期直拉、非原生周期适配层内重采样 | 平台能力与策略验证周期解耦；重采样收口在一处，引擎永远只看到目标周期 |
| 9 | 策略 = 无状态模板，执行器 = 持有参数与状态的运行时实例 | 同一策略多实例参数隔离；回测配置与实盘执行器同一概念，研究到上线无二次翻译 |
| 10 | 新闻情绪走 RSS + CryptoBERT 分类，而非大模型逐条推理 | RSS 免 key、频率稳定；分类模型本地 CPU 可跑（秒级加载、数十 ms/条），情绪是过滤器/上下文而非信号源，不需要生成式模型的表达力 |
| 11 | CryptoBERT 缓存命中时 `HF_HUB_OFFLINE=1` 短路 Hub 检查 | transformers 5.x 会逐文件联网校验（含 chat-template），国内网络下每个文件超时重试数分钟；离线短路后秒开，未命中缓存才走代理下载 |
| 12 | 真实下单走 Gate 裸私有接口；止损用价格触发委托，重锚=先挂新并回读确认，再撤旧 | 与行情同一理由：避开 ccxt load_markets 全量拉取超时；合约张数用单合约公共接口的 quanto_multiplier 换算。重锚语义=替换，先挂新并回读确认，再撤旧保证幂等，可每 bar 调用。触发价用最新成交价（price_type=0），与回测 high/low 触价口径一致 |
| 13 | 交易所凭证与实盘开关做成 settings 表运行时配置（DB 覆盖 env），secret 只写不读 | 自用单用户场景下改 .env + 重启的摩擦大于收益；脱敏回显 + 留空保留原值避免密钥在接口里往返。明文 SQLite 是刻意的自用口径，公网部署需另行加密 |
| 14 | 请求已提交不等于已生效：开仓只发一次，持仓/止损/平仓由执行器核对并有限重试 | 开仓盲目重试会重复加仓，因此只回读实际持仓；平仓可按实际持仓 reduce-only 安全重试；止损必须确认新 id/触发价。初始保护失败先尝试紧急平仓再立即暂停，紧急平仓失败则要求人工介入 |

## 8. 路线图

**一期（回测 + 实盘）**
- [x] 项目骨架 / domain 层 / 回测引擎（已对齐研究基线 v1/v2）/ REST API 骨架
- [x] Gate.io 适配层（裸公共/私有接口：K 线、账户、持仓、真实订单与止损）+ 执行器 CRUD/持久化
- [x] 顶栏设置菜单（Gate 凭证脱敏回显 / secret 只写不读 / 连接测试 / 实盘开关二次确认，SQLite 覆盖 env 且免重启）
- [x] 执行器资金模式（固定账面预算 / 账户实时权益比例，交易间复利，读取失败退回账面）
- [x] 最小资金实网联调（`scripts/live_smoke.py --confirm-real`：1 张 BTC 开平仓、持仓/止损核对、finally 清理）
- [x] 实盘执行器调度（按周期收盘触发 + tick 状态机 + 信号流水 + 失败熔断）
- [x] 重锚止损 v1/v2 双模式（`reanchor_min_bars`，与研究脚本逐 bar 对账一致）
- [x] 前端回测工作台 + 执行器管理界面（暗色终端风，React + shadcn/ui）
- [x] 执行器权益曲线核算（tick 账面记账 + 逐 tick 快照 + VT 滚动定仓 + 抽屉净值图）
- [ ] 实盘通知（信号/熔断推送）
- [x] 回测结果对比页（backtest_runs 存档表 + 跨会话 DB 回源 + 叠加净值曲线与指标表）
- [x] 参数扫描（网格笛卡尔积 ≤24 组，K 线共享一次拉取，逐组自动存档进对比页）
- [x] 信号解释卡（策略 explain 协议 + 流水逐笔推导详情）
- [x] K 线本地缓存（只存已收盘 K 线，尾部 2 根回拉校验，异常降级直拉）
- [x] Walk-Forward 走步验证（滚动起点，OOS 拼接净值自动存档对比页）
- [x] 定投模拟器（份额法 nav 记账，初始资金 + 定期入金）
- [x] 成本敏感性（费率 × 滑点网格重跑，验证策略对成本假设的稳健性）
- [x] 大盘总览页（FNG 恐慌贪婪 + 涨跌家数 + 成交额热力图，60s 缓存）
- [x] 新闻情绪（多源 RSS 定时采集 + 两级去重 + CryptoBERT 打标 + 24h 时间衰减加权聚合）
- [x] 新闻情绪接入执行器 ENV 预警（与 FNG 双指标联动）
- [x] 真实下单链路（Gate 裸私有接口市价 IOC 单 + reduce-only 平仓 + 价格触发止损先挂新并回读确认，再撤旧 + 名义价值杠杆硬顶；默认仍 dry-run，真实单按实际成交价/量记账）
- [x] 实盘保护闭环（开仓单次提交 + 持仓回读 + 止损 id/触发价回读 + 平仓空仓确认 + 有限重试 + 初始保护失败紧急平仓与立即暂停；无固定止盈）

**二期（AI Agent 助手）**
- [ ] 只读工具集（结果查询、归因、信号解释）
- [ ] 写操作确认流（参数变更单）
- [ ] 主动监控（熔断触发、平台扫描恶化、长期水下提醒）
