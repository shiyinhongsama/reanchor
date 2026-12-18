"""API 请求/响应模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from .domain.timeframes import SUPPORTED

_TF_PATTERN = "^(" + "|".join(SUPPORTED) + ")$"


class ExecutionAssumptions(BaseModel):
    allow_reversal: bool = Field(False, description="研究对照模式，信号平仓后允许同一开盘反手")
    funding_per_8h: float = Field(0.0, gt=-1, lt=1, description="每 8 小时固定资金费率，正数多付空收")


class BacktestRequest(ExecutionAssumptions):
    strategy: str = "ema_pullback_v1"
    symbols: list[str] = Field(default=["BTCUSDT"], description="交易对列表，多品种时逐个执行器独立回测")
    timeframe: str = Field(default="1d", pattern=_TF_PATTERN)
    start: datetime | None = None
    end: datetime | None = None
    params: dict = Field(default_factory=dict, description="策略参数，如 {ema_n: 20, slope_k: 8}")
    risk_frac: float = Field(default=0.05, gt=0, le=0.5)
    vol_target: float = Field(default=0.25, ge=0)
    max_leverage: float = Field(default=3.0, gt=0, le=10)
    fee: float = 0.0005
    slippage: float = 0.0002
    initial_equity: float = Field(default=10_000.0, gt=0)
    deposit_amount: float = Field(default=0.0, ge=0, description="定投入金金额（0=不定投）")
    deposit_every_days: int = Field(default=30, ge=1, description="定投入金间隔（天）")


class BacktestJob(BaseModel):
    job_id: str
    status: str            # pending | running | done | failed
    created_at: datetime
    finished_at: datetime | None = None
    error: str | None = None


class SymbolMetrics(BaseModel):
    symbol: str
    total_return: float
    annualized: float
    sharpe: float
    max_drawdown: float
    calmar: float | None = None
    trades: int
    profit_factor: float | None = None
    total_deposited: float | None = None   # 定投模式：累计入金
    net_profit: float | None = None        # 定投模式：账户终值 - 初始资金 - 累计入金


class BacktestResultResponse(BaseModel):
    allow_reversal: bool | None = None
    funding_per_8h: float = 0.0
    job_id: str
    per_symbol: list[SymbolMetrics]
    portfolio: SymbolMetrics | None = None
    # 净值曲线与交易明细通过 /backtests/{job_id}/equity、/trades 分页获取


class BacktestRunSummary(BaseModel):
    """回测存档列表项（对比页用）：headline 指标取组合（多品种）或首个品种。"""
    job_id: str
    status: str
    strategy: str
    symbols: list[str]
    timeframe: str
    params: dict
    risk_frac: float
    vol_target: float
    max_leverage: float
    created_at: datetime
    metrics: SymbolMetrics | None = None
    allow_reversal: bool | None = None  # None 为旧存档
    funding_per_8h: float = 0.0


# ---------- 参数扫描 ----------

SWEEP_MAX_COMBOS = 24


class SweepRequest(ExecutionAssumptions):
    """参数扫描：基准配置 + 网格维度，笛卡尔积展开为多次回测（上限 SWEEP_MAX_COMBOS）。

    每个网格维度给值列表；留空的维度取单值默认。策略参数网格 param_grid 的键
    必须是该策略的合法参数名，值为候选列表。
    """
    strategy: str = "ema_pullback_v1"
    symbols: list[str] = Field(default=["BTCUSDT"])
    timeframe: str = Field(default="1d", pattern=_TF_PATTERN)
    start: datetime | None = None
    end: datetime | None = None
    fee: float = 0.0005
    slippage: float = 0.0002
    initial_equity: float = Field(default=10_000.0, gt=0)
    deposit_amount: float = Field(default=0.0, ge=0)
    deposit_every_days: int = Field(default=30, ge=1)
    max_leverage: float = Field(default=3.0, gt=0, le=10)
    # 网格维度（每个至少 1 个值）
    risk_fracs: list[float] = Field(default=[0.05])
    vol_targets: list[float] = Field(default=[0.25])
    param_grid: dict[str, list[float]] = Field(default_factory=dict)


class SweepJob(BaseModel):
    sweep_id: str
    status: str                     # running | done
    total: int
    done: int
    job_ids: list[str] = Field(default_factory=list)
    created_at: datetime


# ---------- 成本敏感性 ----------

COSTSENS_MAX_CELLS = 16


class CostSensitivityRequest(ExecutionAssumptions):
    """成本敏感性：固定策略与参数，按 费率 × 滑点 网格批量重跑（共享一份 K 线），
    检验策略对交易成本的耐受度。信号与定仓不依赖成本，因此同一网格内交易序列一致，
    收益随成本严格单调——这是验证正确性的不变量。
    """
    strategy: str = "ema_pullback_v1"
    symbols: list[str] = Field(default=["BTCUSDT"])
    timeframe: str = Field(default="1d", pattern=_TF_PATTERN)
    start: datetime | None = None
    end: datetime | None = None
    params: dict = Field(default_factory=dict)
    risk_frac: float = Field(default=0.05, gt=0, le=0.5)
    vol_target: float = Field(default=0.25, ge=0)
    max_leverage: float = Field(default=3.0, gt=0, le=10)
    initial_equity: float = Field(default=10_000.0, gt=0)
    deposit_amount: float = Field(default=0.0, ge=0)
    deposit_every_days: int = Field(default=30, ge=1)
    fees: list[float] = Field(default=[0.0005], description="费率候选（小数，如 0.0005 = 5bp）")
    slippages: list[float] = Field(default=[0.0002], description="滑点候选")


class CostSensitivityJob(BaseModel):
    cs_id: str
    status: str                     # running | done | failed
    total: int
    done: int
    created_at: datetime


class WalkForwardRequest(ExecutionAssumptions):
    """走步验证（Walk-Forward）：区间切成 folds 个顺序窗口，每窗前 train_frac 为
    训练段、其余为样本外测试段。

    - param_grid 非空：每折在训练段内按 criterion 寻优，胜者跑进测试段；
    - param_grid 为空：固定 params 只做样本外评估。
    每个测试段都是「平地起跑」（独立预热，不继承训练段持仓）。
    """
    strategy: str = "ema_pullback_v1"
    symbol: str = "BTCUSDT"
    timeframe: str = Field(default="1d", pattern=_TF_PATTERN)
    start: datetime | None = None
    end: datetime | None = None
    folds: int = Field(default=5, ge=2, le=10)
    train_frac: float = Field(default=0.7, gt=0.3, lt=0.95)
    criterion: str = Field(default="calmar", pattern="^(calmar|sharpe|annualized)$")
    params: dict = Field(default_factory=dict)
    param_grid: dict[str, list[float]] = Field(default_factory=dict)
    risk_frac: float = Field(default=0.05, gt=0, le=0.5)
    vol_target: float = Field(default=0.25, ge=0)
    max_leverage: float = Field(default=3.0, gt=0, le=10)
    fee: float = 0.0005
    slippage: float = 0.0002
    initial_equity: float = Field(default=10_000.0, gt=0)


class LiveOrderRequest(BaseModel):
    symbol: str
    side: str              # long | short | close
    qty: float = Field(default=0.0, ge=0)   # 币数；真实开/平仓必须 >0
    dry_run: bool = True   # 默认演练单，实盘需显式 dry_run=false 且总开关开启


class LiveStatus(BaseModel):
    enabled: bool
    running_executors: int
    open_positions: list[dict]


# ---------- 执行器（策略模板的运行时实例，设计决策 #9） ----------

class ExecutorCreate(BaseModel):
    name: str = ""
    strategy: str = "ema_pullback_v1"
    symbol: str = "BTC/USDT"
    timeframe: str = Field(default="1d", pattern=_TF_PATTERN)
    params: dict = Field(default_factory=dict, description="参数覆盖值，未给定的用策略默认值")
    equity_budget: float = Field(default=1000.0, gt=0, description="账面隔离的资金预算（USDT）")
    equity_mode: str = Field(default="fixed", pattern="^(fixed|account_pct)$",
                             description="fixed=固定预算；account_pct=按账户实时权益比例定仓")
    equity_pct: float = Field(default=1.0, gt=0, le=1.0,
                              description="account_pct 模式下使用账户权益的比例（0-1）")
    risk_frac: float = Field(default=0.05, gt=0, le=0.5)
    vol_target: float = Field(default=1.25, ge=0)
    max_leverage: float = Field(default=3.0, gt=0, le=10)


class ExecutorUpdate(BaseModel):
    name: str | None = None
    params: dict | None = None
    equity_budget: float | None = Field(default=None, gt=0)
    equity_mode: str | None = Field(default=None, pattern="^(fixed|account_pct)$")
    equity_pct: float | None = Field(default=None, gt=0, le=1.0)
    risk_frac: float | None = Field(default=None, gt=0, le=0.5)
    vol_target: float | None = Field(default=None, ge=0)
    max_leverage: float | None = Field(default=None, gt=0, le=10)
    status: str | None = Field(default=None, pattern="^(running|paused)$")


class ExecutorOut(BaseModel):
    id: str
    name: str
    strategy_name: str
    symbol: str
    timeframe: str
    params: dict
    equity_budget: float
    equity_mode: str = "fixed"
    equity_pct: float = 1.0
    risk_frac: float
    vol_target: float
    max_leverage: float
    status: str
    state: dict
    protection: dict | None = None
    latest_signal: dict | None = None   # {id, action, bar_time}，列表页未读高亮用
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ExecutorSignal(BaseModel):
    """执行器当前 dry-run 信号快照：基于最近一根已收盘 K 线。"""
    sizing: dict = Field(default_factory=dict)
    executor_id: str
    symbol: str
    timeframe: str
    as_of: datetime              # 最近一根已收盘 K 线的开盘时间
    position: dict | None = None
    entry_signal: int            # 1 多 / -1 空 / 0 无
    exit_signal: bool
    suggested_qty: float = 0.0
    suggested_stop: float | None = None
    close: float | None = None          # 最近已收盘 bar 收盘价（重锚止损的锚点）
    atr: float | None = None
    slope: float | None = None
    dry_run: bool = True
    note: str = ""
    explain: dict = Field(default_factory=dict, description="信号解释：入场条件逐项检查 + 结论")
