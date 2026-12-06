"""持久化模型（一期最小集，对应设计文档 §5 ER 图）。"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ExecutorModel(Base):
    """执行器：策略模板的运行时实例（设计决策 #9）。

    持有策略参数配置、绑定品种/周期、风险预算与运行时状态（持仓快照）。
    """
    __tablename__ = "executors"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    strategy_name: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    equity_budget: Mapped[float] = mapped_column(Float)
    # 资金模式：fixed=固定预算（账面隔离）；account_pct=按账户实时权益 × equity_pct 定仓
    equity_mode: Mapped[str] = mapped_column(String(16), default="fixed")
    equity_pct: Mapped[float] = mapped_column(Float, default=1.0)
    risk_frac: Mapped[float] = mapped_column(Float, default=0.05)
    vol_target: Mapped[float] = mapped_column(Float, default=0.25)
    max_leverage: Mapped[float] = mapped_column(Float, default=3.0)
    status: Mapped[str] = mapped_column(String(16), default="paused")  # running/paused/stopped
    state: Mapped[dict] = mapped_column(JSON, default=dict)            # {position: {...}} 等
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, onupdate=_utcnow)


class EquitySnapshotModel(Base):
    """执行器权益快照：每次 tick 收盘后落一条（账面权益 = 钱包现金 + 未实现盈亏）。

    记账口径（dry-run，账面隔离，见设计文档 §5）：
    - 成交近似：信号 bar 收盘价成交（live 实际在收盘后数秒下单，偏差可忽略）；
    - 手续费双边按 settings.default_fee 从现金扣减；
    - 未计资金费与滑点（与研究成本模型独立，属监控口径）。
    """
    __tablename__ = "equity_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    executor_id: Mapped[str] = mapped_column(String(32), index=True)
    bar_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    equity: Mapped[float] = mapped_column(Float)          # cash + 未实现盈亏
    cash: Mapped[float] = mapped_column(Float)            # 钱包现金（含已实现盈亏与费用）
    unrealized: Mapped[float] = mapped_column(Float, default=0.0)
    close: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ExecutionTradeModel(Base):
    """执行器成交流水：一行一笔 round-trip，开仓建立、平仓补齐。

    真实单保存订单 ID 与实际成交价；backfilled=True 表示上线前已有持仓的
    本地接续记录，开仓订单 ID 不可考，不从旧信号日志伪造历史成交。
    """
    __tablename__ = "execution_trades"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    executor_id: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[int] = mapped_column(Integer)              # 1 多 / -1 空
    qty: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    backfilled: Mapped[bool] = mapped_column(Boolean, default=False)
    entry_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    entry_bar_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    entry_px: Mapped[float] = mapped_column(Float)
    entry_fee: Mapped[float] = mapped_column(Float, default=0.0)
    entry_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    exit_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_bar_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_px: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gross_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)


class BacktestRunModel(Base):
    """回测运行存档：任务结束后落库，供对比页跨会话查询与叠加对比。

    口径：只存请求、汇总指标与权益曲线（时间+净值，2 位舍入）；
    逐笔交易明细体积大且对比页不需要，仅在内存任务表中保留（会话内可查）。
    """
    __tablename__ = "backtest_runs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)    # job_id
    status: Mapped[str] = mapped_column(String(16))                  # done | failed
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    strategy: Mapped[str] = mapped_column(String(64))
    symbols: Mapped[list] = mapped_column(JSON, default=list)
    timeframe: Mapped[str] = mapped_column(String(8))
    request: Mapped[dict] = mapped_column(JSON, default=dict)        # 完整请求（风险/费用/参数）
    summary: Mapped[dict] = mapped_column(JSON, default=dict)        # {per_symbol, portfolio}
    equity: Mapped[dict] = mapped_column(JSON, default=dict)         # {symbol: [[iso_t, v], ...]}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BarsCacheModel(Base):
    """K 线本地缓存：已收盘 bar 落库，回测/扫描/信号/图表共用，避免重复拉取。

    纪律：只缓存「已收盘」的 bar（open_time + 周期 <= 入库时刻）；
    进行中的 bar 永不入库，防前视口径与引擎一致。
    """
    __tablename__ = "bars_cache"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float, default=0.0)


class SignalLogModel(Base):
    """执行器信号/动作流水：每次 bar 收盘触发后落一条（含错误与熔断事件）。"""
    __tablename__ = "signal_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    executor_id: Mapped[str] = mapped_column(String(32), index=True)
    bar_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    action: Mapped[str] = mapped_column(String(16))     # open/close/trail_stop/hold/error/circuit_break
    entry_signal: Mapped[int] = mapped_column(Integer, default=0)
    exit_signal: Mapped[bool] = mapped_column(Boolean, default=False)
    side: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qty: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop: Mapped[float | None] = mapped_column(Float, nullable=True)
    atr: Mapped[float | None] = mapped_column(Float, nullable=True)
    slope: Mapped[float | None] = mapped_column(Float, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class NewsModel(Base):
    """新闻条目：多源 RSS 定时采集，去重入库后由情绪模型打标。

    - id = url 的 sha1 前 16 位（天然幂等去重键）；
    - title_hash = 规范化标题的 sha1 前 16 位（同稿不同源跨站去重）；
    - sentiment: bullish / bearish / neutral（CryptoBERT），score ∈ [-1, 1]；
      中文源暂不打分（lang=zh，sentiment=None）。
    """
    __tablename__ = "news"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    title_hash: Mapped[str] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(1000), default="")
    lang: Mapped[str] = mapped_column(String(8), default="en")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                          nullable=True, index=True)
    sentiment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SettingModel(Base):
    """键值运行时设置（交易所凭证、实盘开关等）：UI 修改即生效，DB 优先于环境变量。

    注意：api_secret 以明文存于本地 SQLite，仅适合单用户自用部署；
    公网/多人部署必须先做加密存储与访问加固。
    """
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(512), default="")
