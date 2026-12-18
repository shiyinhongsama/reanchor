import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Check, Pause, Play, Plus, RefreshCw, Square, Trash2, X } from "lucide-react";
import {
  api, seenSignals, TIMEFRAMES,
  type Executor, type Sizing, type ExecutorBar, type ExecutorSignal, type MarketEnv, type MarketOverview, type SchedulerJob, type SignalExplain, type SignalLog, type StrategyInfo,
} from "@/lib/api";
import { num, pct, pnlClass, px, ts } from "@/lib/format";
import EquityChart from "@/components/EquityChart";
import CandleChart, { type TradeMarker } from "@/components/CandleChart";
import ExecutorTradeTabs from "@/components/ExecutorTradeTabs";
import ProtectionPanel, { SizingDetails } from "@/components/ProtectionPanel";
import Metric from "@/components/Metric";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from "@/components/ui/alert-dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ACTION_LABEL, executorActionLabel } from "@/lib/executorDisplay";
import { executorChartOverlays } from "@/lib/executorChart";

const STATUS_LED: Record<string, { cls: string; label: string }> = {
  running: { cls: "led-live", label: "运行中" },
  paused: { cls: "led-off", label: "已暂停" },
  stopped: { cls: "led-down", label: "已停止" },
};

const CHK_LABEL: Record<string, string> = {
  prev_above: "前收站上 EMA", prev_below: "前收跌破 EMA",
  touched: "当根触及 EMA", reclaimed: "收回 EMA 上方", rejected: "压回 EMA 下方",
  slope_ok: "斜率同向",
};

/** 大盘环境提示：双指标（FNG × 新闻情绪）× 持仓方向 → 顺势/逆势标签。 */
function envHint(env: MarketEnv | null, side: number): { label: string; cls: string } | null {
  if (!env || side === 0) return null;
  // 共振优先：极端 FNG 与同向新闻情绪叠加，信号最强
  if (env.resonance === "bearish") {
    return side > 0
      ? { label: "恐慌+利空共振 · 逆势多", cls: "text-warn" }
      : { label: "恐慌+利空共振 · 顺势空", cls: "text-up" };
  }
  if (env.resonance === "bullish") {
    return side > 0
      ? { label: "贪婪+利好共振 · 顺势多", cls: "text-up" }
      : { label: "贪婪+利好共振 · 逆势空", cls: "text-warn" };
  }
  // 新闻单指标极端（无 FNG 极端）
  if (env.news_state === "bearish") {
    return side > 0
      ? { label: "新闻利空期逆势多", cls: "text-warn" }
      : { label: "新闻利空期顺势空", cls: "text-up" };
  }
  if (env.news_state === "bullish") {
    return side > 0
      ? { label: "新闻利好期顺势多", cls: "text-up" }
      : { label: "新闻利好期逆势空", cls: "text-warn" };
  }
  const fng = env.fng?.value;
  if (fng == null) return null;
  if (fng <= 20) {
    return side > 0
      ? { label: "恐慌期逆势多", cls: "text-warn" }
      : { label: "恐慌期顺势空", cls: "text-up" };
  }
  if (fng >= 80) {
    return side > 0
      ? { label: "贪婪期顺势多", cls: "text-up" }
      : { label: "贪婪期逆势空", cls: "text-warn" };
  }
  return null;
}

/** 信号解释卡：入场条件逐项 ✓/✗ + 人类可读结论。 */
function ExplainCard({ explain }: { explain: SignalExplain }) {
  const side = (title: string, chk?: Record<string, boolean>) => chk && (
    <div>
      <div className="section-label mb-1">{title}</div>
      <div className="space-y-0.5">
        {Object.entries(chk).map(([k, ok]) => (
          <div key={k} className="flex items-center gap-1.5 text-[10px]">
            {ok ? <Check size={11} className="shrink-0 text-up" />
                : <X size={11} className="shrink-0 text-muted-foreground" />}
            <span className={ok ? "" : "text-muted-foreground"}>{CHK_LABEL[k] ?? k}</span>
          </div>
        ))}
      </div>
    </div>
  );
  return (
    <div className="col-span-2 border border-border bg-panel p-2.5">
      {explain.reason && <div className="text-[11px] leading-relaxed">{explain.reason}</div>}
      {(explain.long || explain.short) && (
        <div className="mt-2 grid grid-cols-2 gap-2">
          {side("多侧条件", explain.long)}
          {side("空侧条件", explain.short)}
        </div>
      )}
      {explain.dist_atr != null && (
        <div className="num mt-2 text-[10px] text-muted-foreground">
          EMA {px(explain.ema)} · 价格距 EMA {explain.dist_atr > 0 ? "+" : ""}{num(explain.dist_atr, 1)} ATR
        </div>
      )}
    </div>
  );
}

function CreateExecutorDialog({ strategies, onCreated }: { strategies: StrategyInfo[]; onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({
    name: "", strategy: "ema_pullback_v1", symbol: "BTCUSDT", timeframe: "1d",
    equity_budget: 1000, risk_pct: 5, vol_target: 1.25, max_leverage: 3,
    equity_mode: "fixed" as "fixed" | "account_pct", equity_pct: 100,
  });
  const [params, setParams] = useState<Record<string, number | string>>({});
  const [busy, setBusy] = useState(false);
  const info = strategies.find((s) => s.name === form.strategy);

  const submit = async () => {
    setBusy(true);
    try {
      await api.createExecutor({
        name: form.name || undefined,
        strategy: form.strategy,
        symbol: form.symbol,
        timeframe: form.timeframe,
        params,
        equity_budget: form.equity_budget,
        equity_mode: form.equity_mode,
        equity_pct: form.equity_pct / 100,
        risk_frac: form.risk_pct / 100,
        vol_target: form.vol_target,
        max_leverage: form.max_leverage,
      });
      toast.success("执行器已创建（默认暂停状态）");
      setOpen(false);
      onCreated();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" className="h-8 text-xs"><Plus size={13} className="mr-1" />新建执行器</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto border-border bg-card p-4 sm:max-w-md sm:p-6">
        <DialogHeader><DialogTitle className="text-sm tracking-wider">从策略模板创建执行器</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-3 min-[420px]:grid-cols-2">
            <div className="min-[420px]:col-span-2">
              <Label className="text-[10px] text-muted-foreground">名称（留空自动生成）</Label>
              <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className="h-8 text-xs" />
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">策略模板</Label>
              <Select value={form.strategy} onValueChange={(v) => {
                setForm({ ...form, strategy: v });
                const si = strategies.find((s) => s.name === v);
                if (si) setParams(Object.fromEntries(Object.entries(si.params).map(([k, p]) => [k, p.default])));
              }}>
                <SelectTrigger className="h-8 text-xs"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {strategies.map((s) => <SelectItem key={s.name} value={s.name} className="text-xs">{s.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">交易对</Label>
              <Input value={form.symbol} onChange={(e) => setForm({ ...form, symbol: e.target.value })} className="h-8 font-mono text-xs" />
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">周期</Label>
              <Select value={form.timeframe} onValueChange={(v) => setForm({ ...form, timeframe: v })}>
                <SelectTrigger className="h-8 text-xs"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {TIMEFRAMES.map((tf) => <SelectItem key={tf} value={tf} className="text-xs">{tf}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">资金模式</Label>
              <Select value={form.equity_mode}
                      onValueChange={(v) => setForm({ ...form, equity_mode: v as "fixed" | "account_pct" })}>
                <SelectTrigger className="h-8 text-xs"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="fixed">固定预算</SelectItem>
                  <SelectItem value="account_pct">账户余额比例</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div>
              {form.equity_mode === "fixed" ? (
                <>
                  <Label className="text-[10px] text-muted-foreground">资金预算 USDT</Label>
                  <Input type="number" value={form.equity_budget}
                         onChange={(e) => setForm({ ...form, equity_budget: +e.target.value })} className="h-8 text-xs" />
                </>
              ) : (
                <>
                  <Label className="text-[10px] text-muted-foreground">账户权益比例 %</Label>
                  <Input type="number" min={1} max={100} value={form.equity_pct}
                         onChange={(e) => setForm({ ...form, equity_pct: +e.target.value })} className="h-8 text-xs" />
                </>
              )}
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">单笔风险 %</Label>
              <Input type="number" step={0.5} value={form.risk_pct}
                onChange={(e) => setForm({ ...form, risk_pct: +e.target.value })} className="h-8 text-xs" />
            </div>
            <div>
              <Label className="text-[10px] text-muted-foreground">VT / 策略敞口上限（不修改 Gate 杠杆）</Label>
              <div className="flex gap-1">
                <Input type="number" step={0.05} value={form.vol_target}
                  onChange={(e) => setForm({ ...form, vol_target: +e.target.value })} className="h-8 text-xs" />
                <Input type="number" step={0.5} value={form.max_leverage}
                  onChange={(e) => setForm({ ...form, max_leverage: +e.target.value })} className="h-8 text-xs" />
              </div>
            </div>
          </div>
          {info && Object.keys(info.params).length > 0 && (
            <div>
              <div className="section-label mb-2">策略参数</div>
              <div className="grid grid-cols-2 gap-2">
                {Object.entries(info.params).map(([k, spec]) => (
                  <div key={k}>
                    <Label className="text-[10px] text-muted-foreground">{k}</Label>
                    {spec.options ? (
                      <Select value={String(params[k] ?? spec.default)}
                        onValueChange={(v) => setParams({ ...params, [k]: v })}>
                        <SelectTrigger className="h-8 text-xs"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          {spec.options.map((o) => <SelectItem key={o} value={o} className="text-xs">{o}</SelectItem>)}
                        </SelectContent>
                      </Select>
                    ) : (
                      <Input type="number" step={spec.type === "int" ? 1 : 0.1}
                        value={params[k] ?? spec.default as number}
                        onChange={(e) => setParams({ ...params, [k]: +e.target.value })}
                        className="h-8 text-xs" />
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
          <Button onClick={submit} disabled={busy} className="h-8 w-full text-xs">创建</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function ExecutorActions({ ex, mobile = false, onToggle, onChanged }: {
  ex: Executor;
  mobile?: boolean;
  onToggle: (ex: Executor) => void;
  onChanged: () => void;
}) {
  return (
    <div className={`flex items-center ${mobile ? "gap-2" : "justify-end gap-1"}`}>
      {ex.status !== "stopped" && (
        <Button size="sm" variant={mobile ? "outline" : "ghost"}
          className={mobile ? "h-9 px-3 text-xs" : "h-7 w-7 p-0"}
          onClick={() => onToggle(ex)} title={ex.status === "running" ? "暂停" : "启动"}>
          {ex.status === "running" ? <Pause size={12} /> : <Play size={12} />}
          {mobile && <span className="ml-1.5">{ex.status === "running" ? "暂停" : "启动"}</span>}
        </Button>
      )}
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button size="sm" variant={mobile ? "outline" : "ghost"}
            className={`${mobile ? "h-9 px-3 text-xs" : "h-7 w-7 p-0"} text-muted-foreground hover:text-down`}
            title={ex.status === "stopped" ? "永久删除" : "停止"}>
            {ex.status === "stopped" ? <Trash2 size={12} /> : <Square size={12} />}
            {mobile && <span className="ml-1.5">{ex.status === "stopped" ? "永久删除" : "停止"}</span>}
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto border-border bg-card">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-sm">
              {ex.status === "stopped" ? `永久删除 ${ex.name}？` : `停止执行器 ${ex.name}？`}
            </AlertDialogTitle>
            <AlertDialogDescription className="text-xs leading-relaxed">
              {ex.status === "stopped"
                ? "将永久删除本地配置、信号流水、成交记录和权益快照，无法恢复。不会在 Gate 平仓或撤单；如有残余持仓或委托，请先在 Gate 处理。"
                : "停止后将摘除调度任务并保留历史记录，之后可永久删除。不会自动平仓或撤销 Gate 委托。"}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="h-9 text-xs">取消</AlertDialogCancel>
            <AlertDialogAction className="h-9 bg-destructive text-xs text-destructive-foreground"
              onClick={async () => {
                try {
                  if (ex.status === "stopped") {
                    await api.purgeExecutor(ex.id);
                    toast.success("已永久删除");
                  } else {
                    await api.deleteExecutor(ex.id);
                    toast.success("已停止");
                  }
                  onChanged();
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : String(err));
                }
              }}>
              {ex.status === "stopped" ? "永久删除" : "确认停止"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export default function ExecutorsPage() {
  const [executors, setExecutors] = useState<Executor[]>([]);
  const [strategies, setStrategies] = useState<StrategyInfo[]>([]);
  const [jobs, setJobs] = useState<SchedulerJob[]>([]);
  const [current, setCurrent] = useState<Executor | null>(null);
  const [signal, setSignal] = useState<ExecutorSignal | null>(null);
  const [signalError, setSignalError] = useState<string | null>(null);
  const [logs, setLogs] = useState<SignalLog[]>([]);
  const [equityPts, setEquityPts] = useState<{ t: string; equity: number; cash: number; unrealized: number }[]>([]);
  const [bars, setBars] = useState<ExecutorBar[]>([]);
  const [barsLoading, setBarsLoading] = useState(false);
  const [signalBusy, setSignalBusy] = useState(false);
  const [expandedLog, setExpandedLog] = useState<number | null>(null);
  const [, setSeenTick] = useState(0);
  const [mkt, setMkt] = useState<MarketOverview | null>(null);
  const [env, setEnv] = useState<MarketEnv | null>(null);
  // 抽屉打开时的已读水位：流水里 id 大于它的行视为"新信号"高亮
  const seenAtOpen = useRef<Record<string, number>>({});

  const reload = useCallback(async (silent = false) => {
    try {
      const [ex, sc] = await Promise.all([api.executors(), api.scheduler()]);
      setExecutors(ex);
      setJobs(sc.jobs);
      // 抽屉开着时同步最新状态（持仓/权益/状态机），不打断用户查看
      setCurrent((cur) => (cur ? ex.find((e) => e.id === cur.id) ?? cur : cur));
    } catch {
      const stale = (e: Executor): Executor => e.protection
        ? { ...e, protection: { status: "stale", checked_at: e.protection.checked_at } } : e;
      setExecutors((rows) => rows.map(stale));
      setCurrent((cur) => cur && stale(cur));
      if (!silent) toast.error("无法连接后端");
    }
  }, []);

  useEffect(() => {
    reload();
    api.strategies().then((r) => setStrategies(r.strategies)).catch(() => {});
    const id = setInterval(() => reload(true), 5_000);   // 列表 5s 静默轮询
    return () => clearInterval(id);
  }, [reload]);

  // 大盘环境：60s 一拍（后端同频缓存）；失败静默，不阻塞执行器列表
  useEffect(() => {
    const load = () => {
      api.marketOverview().then(setMkt).catch(() => {});
      api.marketEnv().then(setEnv).catch(() => {});   // 双指标（FNG × 新闻情绪）
    };
    load();
    const id = setInterval(load, 60_000);
    return () => clearInterval(id);
  }, []);

  const markSeen = (executorId: string, signals: SignalLog[]) => {
    const maxId = Math.max(0, ...signals.map((s) => s.id));
    if (maxId) {
      seenSignals.mark(executorId, maxId);
      setSeenTick((t) => t + 1);
    }
  };

  // 抽屉打开期间：流水与权益 5s 轮询；K 线 30s 一拍；看流水即视为已读
  useEffect(() => {
    if (!current) return;
    let tick = 0;
    const id = setInterval(async () => {
      tick += 1;
      try {
        const lg = await api.executorSignals(current.id);
        setLogs(lg.signals);
        markSeen(current.id, lg.signals);
      } catch { /* 静默，下一拍重试 */ }
      try {
        const eq = await api.executorEquity(current.id);
        setEquityPts(eq.points);
      } catch { /* 静默 */ }
      if (tick % 6 === 1) {
        try {
          const b = await api.executorBars(current.id);
          setBars(b.bars);
        } catch { /* 静默 */ }
      }
    }, 5_000);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id]);

  const openDetail = async (ex: Executor) => {
    seenAtOpen.current[ex.id] = seenSignals.get()[ex.id] ?? 0;
    setCurrent(ex);
    setSignal(null);
    setSignalError(null);
    setBars([]);
    try {
      const lg = await api.executorSignals(ex.id);
      setLogs(lg.signals);
      markSeen(ex.id, lg.signals);
    } catch { setLogs([]); }
    try {
      const eq = await api.executorEquity(ex.id);
      setEquityPts(eq.points);
    } catch { setEquityPts([]); }
    setBarsLoading(true);
    try {
      const b = await api.executorBars(ex.id);
      setBars(b.bars);
    } catch { /* 图表区显示空态 */ } finally {
      setBarsLoading(false);
    }
  };

  // 信号流水 → K 线标记：开仓箭头 / 平仓圆点（配对开仓价定盈亏色）/ 重锚小方块
  const markers: TradeMarker[] = (() => {
    const chrono = [...logs].reverse();          // 流水是倒序，翻回时间正序配对
    const out: TradeMarker[] = [];
    let open: { side: 1 | -1; px: number | null } | null = null;
    for (const lg of chrono) {
      if (!lg.bar_time) continue;
      const closePx = typeof lg.detail?.close === "number" ? lg.detail.close : null;
      if (lg.action === "open" && lg.side) {
        open = { side: lg.side > 0 ? 1 : -1, px: closePx };
        out.push({ t: lg.bar_time, side: open.side, phase: "entry",
                   text: open.side > 0 ? "开多" : "开空" });
      } else if (lg.action === "close" && open) {
        const win = open.px != null && closePx != null
          ? (closePx - open.px) * open.side > 0 : undefined;
        out.push({ t: lg.bar_time, side: open.side, phase: "exit", win, text: "平" });
        open = null;
      } else if (lg.action === "trail_stop" && lg.side) {
        out.push({ t: lg.bar_time, side: lg.side > 0 ? 1 : -1, phase: "trail", text: "锚" });
      }
    }
    return out;
  })();
  const overlays = current ? executorChartOverlays(current, bars) : [];

  const toggle = async (ex: Executor) => {
    const next = ex.status === "running" ? "paused" : "running";
    try {
      await api.updateExecutor(ex.id, { status: next });
      toast.success(next === "running" ? `已启动：${ex.name}` : `已暂停：${ex.name}`);
      reload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const fetchSignal = async () => {
    if (!current) return;
    setSignalBusy(true);
    setSignal(null);
    setSignalError(null);
    try {
      setSignal(await api.executorSignal(current.id));
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setSignalError(message);
      toast.error(message);
    } finally {
      setSignalBusy(false);
    }
  };

  const nextRun = (id: string) => jobs.find((j) => j.executor_id === id)?.next_run;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2.5 sm:px-4">
        <span className="section-label">EXECUTORS / 执行器（{executors.length}）</span>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" className="h-8 text-xs" onClick={() => reload()}>
            <RefreshCw size={12} className="mr-1" />刷新
          </Button>
          <CreateExecutorDialog strategies={strategies} onCreated={() => reload()} />
        </div>
      </div>

      {/* 大盘环境条：双指标任一极端时高亮预警，同向共振再叠加醒目提示 */}
      {mkt && (
        <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-2 text-[10px] sm:px-4 ${
          (env?.alert || (mkt.fng && (mkt.fng.value <= 20 || mkt.fng.value >= 80)))
            ? "border-warn/40 bg-warn/10" : "border-border bg-card"
        }`}>
          <span className="section-label">ENV / 大盘环境</span>
          {mkt.fng ? (
            <span>
              恐慌贪婪 <span className={`num font-bold ${mkt.fng.value <= 25 ? "text-down" : mkt.fng.value >= 75 ? "text-up" : ""}`}>
                {mkt.fng.value}
              </span>
              {mkt.fng.value <= 20 && <span className="ml-1 text-warn">极度恐慌期 · 注意逆势开仓风险</span>}
              {mkt.fng.value >= 80 && <span className="ml-1 text-warn">极度贪婪期 · 注意追高与逆势做空风险</span>}
            </span>
          ) : (
            <span className="text-muted-foreground">恐慌贪婪指数暂不可用</span>
          )}
          {env?.news && env.news.score != null && (
            <span>
              新闻情绪 <span className={`num font-bold ${
                env.news_state === "bearish" ? "text-down" : env.news_state === "bullish" ? "text-up" : ""
              }`}>
                {env.news.score >= 0 ? "+" : ""}{env.news.score.toFixed(3)}
              </span>
              <span className="text-muted-foreground">（{env.news.count} 条）</span>
              {env.news_state === "bearish" && <span className="ml-1 text-warn">新闻利空期</span>}
              {env.news_state === "bullish" && <span className="ml-1 text-warn">新闻利好期</span>}
            </span>
          )}
          {env?.resonance && (
            <span className="font-bold text-warn">
              {env.resonance === "bearish" ? "⚠ 恐慌+利空共振" : "⚠ 贪婪+利好共振"}
            </span>
          )}
          <span className="text-muted-foreground">
            涨 <span className="num text-up">{mkt.breadth.advancers}</span> /
            跌 <span className="num text-down">{mkt.breadth.decliners}</span>
          </span>
          {mkt.breadth.avg_change_pct != null && (
            <span className="text-muted-foreground">
              均涨跌 <span className={`num ${pnlClass(mkt.breadth.avg_change_pct)}`}>
                {mkt.breadth.avg_change_pct >= 0 ? "+" : ""}{mkt.breadth.avg_change_pct.toFixed(2)}%
              </span>
            </span>
          )}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-auto">
        {executors.length === 0 ? (
          <div className="m-4 flex h-48 items-center justify-center border border-dashed border-border text-xs text-muted-foreground">
            &gt; 还没有执行器。从策略模板创建一个，启动后它将按周期自动产生信号。
          </div>
        ) : (
          <>
          <div data-desktop-table="executors" className="hidden md:block">
            <Table>
              <TableHeader className="sticky top-0 bg-card">
                <TableRow className="border-border hover:bg-transparent">
                  <TableHead className="text-[10px]">状态</TableHead>
                  <TableHead className="text-[10px]">名称</TableHead>
                  <TableHead className="text-[10px]">品种</TableHead>
                  <TableHead className="text-[10px]">周期</TableHead>
                  <TableHead className="text-[10px] text-right">风险</TableHead>
                  <TableHead className="text-[10px] text-right">预算</TableHead>
                  <TableHead className="text-[10px] text-right">账面权益</TableHead>
                  <TableHead className="text-[10px]">持仓</TableHead>
                  <TableHead className="text-[10px]">环境</TableHead>
                  <TableHead className="text-[10px]">下次触发</TableHead>
                  <TableHead className="text-[10px] text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {executors.map((ex) => {
                  const st = STATUS_LED[ex.status] ?? STATUS_LED.paused;
                  const pos = ex.state?.position;
                  const unread = ex.latest_signal != null
                    && ex.latest_signal.id > (seenSignals.get()[ex.id] ?? 0);
                  const latestAction = ex.latest_signal
                    ? executorActionLabel(ex.latest_signal.action, pos != null)
                    : null;
                  return (
                    <TableRow key={ex.id} className="cursor-pointer border-border/60 transition-colors hover:bg-panel"
                      onClick={() => openDetail(ex)}>
                      <TableCell className="py-2">
                        <span className="flex items-center gap-1.5 text-[11px]"><span className={st.cls} />{st.label}</span>
                      </TableCell>
                      <TableCell className="py-2 text-[11px] font-medium">
                        {ex.name}
                        <ProtectionPanel ex={ex} compact />
                        {unread && (
                          <span className="ml-2 inline-flex items-center gap-1 text-[10px] text-primary" title={`新信号：${latestAction}`}>
                            <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-primary" />{latestAction}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="py-2 font-mono text-[11px]">{ex.symbol}</TableCell>
                      <TableCell className="py-2 text-[11px] text-muted-foreground">{ex.timeframe}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">{pct(ex.risk_frac, 1).replace("+", "")}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">
                        {ex.equity_mode === "account_pct" ? `账户×${num(ex.equity_pct * 100, 1)}%` : num(ex.equity_budget, 0)}
                      </TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">
                        {ex.state?.last_equity != null ? (() => {
                          const pnlR = ex.state.last_equity! / ex.equity_budget - 1;
                          return <span className={pnlClass(pnlR)}>{num(ex.state.last_equity, 1)}<span className="ml-1 text-[10px] opacity-80">{pct(pnlR, 1)}</span></span>;
                        })() : <span className="text-muted-foreground">—</span>}
                      </TableCell>
                      <TableCell className="py-2 text-[11px]">
                        {pos ? <span className={pos.side > 0 ? "text-up" : "text-down"}>{pos.side > 0 ? "多" : "空"} {num(pos.qty, 4)}</span>
                          : <span className="text-muted-foreground">空仓</span>}
                      </TableCell>
                      <TableCell className="py-2 text-[11px]">
                        {(() => {
                          const hint = pos ? envHint(env, pos.side) : null;
                          return hint ? <span className={`text-[10px] ${hint.cls}`}>{hint.label}</span> : <span className="text-muted-foreground">—</span>;
                        })()}
                      </TableCell>
                      <TableCell className="num py-2 text-[11px] text-muted-foreground">{ex.status === "running" ? ts(nextRun(ex.id)) : "—"}</TableCell>
                      <TableCell className="py-2 text-right" onClick={(e) => e.stopPropagation()}>
                        <ExecutorActions ex={ex} onToggle={toggle} onChanged={() => reload()} />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>

          <div data-mobile-list="executors" className="divide-y divide-border md:hidden">
            {executors.map((ex) => {
              const st = STATUS_LED[ex.status] ?? STATUS_LED.paused;
              const pos = ex.state?.position;
              const unread = ex.latest_signal != null && ex.latest_signal.id > (seenSignals.get()[ex.id] ?? 0);
              const latestAction = ex.latest_signal ? executorActionLabel(ex.latest_signal.action, pos != null) : null;
              const pnlR = ex.state?.last_equity != null ? ex.state.last_equity / ex.equity_budget - 1 : null;
              const hint = pos ? envHint(env, pos.side) : null;
              return (
                <div key={ex.id} data-mobile-item className="bg-card">
                  <button type="button" className="w-full space-y-3 p-3 text-left" onClick={() => openDetail(ex)}>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate text-xs font-medium">{ex.name}</div>
                        <div className="mt-1 font-mono text-[10px] text-muted-foreground">{ex.symbol} · {ex.timeframe}</div>
                      </div>
                      <span className="flex shrink-0 items-center gap-1.5 text-[10px]"><span className={st.cls} />{st.label}</span>
                    </div>
                    <ProtectionPanel ex={ex} compact />
                    {unread && <div className="flex items-center gap-1 text-[10px] text-primary"><span className="h-1.5 w-1.5 rounded-full bg-primary" />新信号：{latestAction}</div>}
                    <div className="grid grid-cols-2 gap-x-3 gap-y-3 text-[11px]">
                      <div><div className="section-label">风险</div><div className="num mt-1">{pct(ex.risk_frac, 1).replace("+", "")}</div></div>
                      <div><div className="section-label">预算</div><div className="num mt-1">{ex.equity_mode === "account_pct" ? `账户×${num(ex.equity_pct * 100, 1)}%` : num(ex.equity_budget, 0)}</div></div>
                      <div><div className="section-label">账面权益</div><div className={`num mt-1 ${pnlClass(pnlR)}`}>{ex.state?.last_equity != null ? `${num(ex.state.last_equity, 1)} · ${pct(pnlR, 1)}` : "—"}</div></div>
                      <div><div className="section-label">持仓</div><div className={`num mt-1 ${pos ? (pos.side > 0 ? "text-up" : "text-down") : "text-muted-foreground"}`}>{pos ? `${pos.side > 0 ? "多" : "空"} ${num(pos.qty, 4)}` : "空仓"}</div></div>
                      <div><div className="section-label">环境</div><div className={`mt-1 text-[10px] ${hint?.cls ?? "text-muted-foreground"}`}>{hint?.label ?? "—"}</div></div>
                      <div><div className="section-label">下次触发</div><div className="num mt-1 text-[10px] text-muted-foreground">{ex.status === "running" ? ts(nextRun(ex.id)) : "—"}</div></div>
                    </div>
                  </button>
                  <div className="flex items-center justify-between border-t border-border/60 px-3 py-2">
                    <span className="text-[10px] text-muted-foreground">点击卡片查看详情</span>
                    <ExecutorActions ex={ex} mobile onToggle={toggle} onChanged={() => reload()} />
                  </div>
                </div>
              );
            })}
          </div>
          </>
        )}
      </div>

      {/* 执行器详情抽屉 */}
      <Sheet open={!!current} onOpenChange={(o) => !o && setCurrent(null)}>
        <SheetContent className="w-full max-w-full overflow-y-auto border-l border-border bg-card pb-[calc(1rem+env(safe-area-inset-bottom))] sm:w-[560px] sm:max-w-[560px]">
          {current && (
            <>
              <SheetHeader>
                <SheetTitle className="flex items-center gap-2 text-sm">
                  <span className={STATUS_LED[current.status]?.cls ?? "led-off"} />
                  {current.name}
                </SheetTitle>
              </SheetHeader>
              <div className="mt-4 space-y-4">
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div className="border border-border p-2"><div className="section-label">品种/周期</div>
                    <div className="mt-1 font-mono">{current.symbol} · {current.timeframe}</div></div>
                  <div className="border border-border p-2"><div className="section-label">风险/预算</div>
                    <div className="num mt-1">{pct(current.risk_frac, 1).replace("+", "")} · {current.equity_mode === "account_pct" ? `账户×${num(current.equity_pct * 100, 1)}%` : `${num(current.equity_budget, 0)}U`}</div></div>
                </div>

                <ProtectionPanel ex={current} />
                {current.state.position && <SizingDetails data={current.state.position.sizing} />}
                <div>
                  <div className="section-label mb-2">本地账面权益 · 初始 {num(current.equity_budget)} U</div>
                  {equityPts.length > 0 ? (() => {
                    const latest = equityPts[equityPts.length - 1];
                    const pnl = latest.equity - current.equity_budget;
                    return (
                      <>
                        <div className="mb-2 grid grid-cols-3 gap-2">
                          <Metric label="账面权益" value={`${num(latest.equity, 2)}U`} />
                          <Metric label="累计盈亏" value={`${pnl >= 0 ? "+" : ""}${num(pnl, 2)}U`}
                            tone={pnl > 0 ? "up" : pnl < 0 ? "down" : "plain"} />
                          <Metric label="持仓浮盈" value={`${latest.unrealized >= 0 ? "+" : ""}${num(latest.unrealized, 2)}U`}
                            tone={latest.unrealized > 0 ? "up" : latest.unrealized < 0 ? "down" : "plain"} />
                        </div>
                        <div className="border border-border p-1">
                          <EquityChart
                            series={[{ name: "equity", color: "#22d3ee", width: 2,
                              points: equityPts.map((p) => ({ t: p.t, v: p.equity })) }]}
                            height={170} />
                        </div>
                      </>
                    );
                  })() : (
                    <div className="flex h-20 items-center justify-center border border-dashed border-border text-[11px] text-muted-foreground">
                      暂无记账（启动后每根 bar 收盘落一条快照）
                    </div>
                  )}
                </div>

                {current.state?.position && (
                  <div className="border border-border bg-panel p-3">
                    <div className="section-label mb-2">本地持仓</div>
                    <div className="grid grid-cols-3 gap-2 text-[11px]">
                      <div>方向 <span className={current.state.position.side > 0 ? "text-up" : "text-down"}>
                        {current.state.position.side > 0 ? "多" : "空"}</span></div>
                      <div>数量 <span className="num">{num(current.state.position.qty, 4)}</span></div>
                      <div>目标止损 <span className="num">{px(current.state.position.current_stop)}</span></div>
                    </div>
                  </div>
                )}

                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <span className="section-label">当前信号（DRY-RUN）</span>
                    <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={fetchSignal} disabled={signalBusy}>
                      {signalBusy ? "计算中…" : "计算当前信号"}
                    </Button>
                  </div>
                  {signal ? (
                    <div className="grid grid-cols-2 gap-2">
                      <Metric label="入场信号"
                        value={signal.entry_signal > 0 ? "多 ▲" : signal.entry_signal < 0 ? "空 ▼" : "无"}
                        tone={signal.entry_signal > 0 ? "up" : signal.entry_signal < 0 ? "down" : "plain"} />
                      <Metric label="出场信号" value={signal.exit_signal ? "是" : "否"} />
                      <Metric label="收盘价" value={px(signal.close)} />
                      <Metric label="ATR / 斜率" value={`${px(signal.atr)} / ${num(signal.slope, 2)}`} />
                      {signal.suggested_qty > 0 && <>
                        <Metric label="建议数量" value={num(signal.suggested_qty, 4)} />
                        <Metric label="建议止损" value={px(signal.suggested_stop)} />
                      </>}
                      {signal.explain && <ExplainCard explain={signal.explain} />}
                      <div className="col-span-2 text-[10px] text-muted-foreground">
                        K 线开盘时间 {ts(signal.as_of)}（UTC）· 已收盘 · {signal.note}
                      </div>
                    </div>
                  ) : signalError ? (
                    <div role="alert" className="flex h-20 flex-col items-center justify-center gap-1 border border-dashed border-warn/60 px-3 text-center text-[11px] text-warn">
                      <span>本次刷新失败：{signalError}</span>
                      <span className="text-[10px] text-muted-foreground">旧结果已清除，请稍后重试或查看信号流水中的错误详情</span>
                    </div>
                  ) : (
                    <div className="flex h-20 items-center justify-center border border-dashed border-border text-[11px] text-muted-foreground">
                      点击"计算当前信号"获取实时快照
                    </div>
                  )}
                </div>

                {/* K 线 + 均线 + 信号标记：斜率与开平仓/重锚位置对照 */}
                <div>
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
                    <span className="section-label">K 线 · {current.symbol} {current.timeframe}</span>
                    <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
                      {overlays.map((line) => (
                        <span key={line.name} className="inline-flex items-center gap-1.5">
                          <span className="inline-block h-0.5 w-3" style={{ backgroundColor: line.color }} />
                          <span>{line.name}</span>
                        </span>
                      ))}
                      <span>▲开多 ▼开空 ●平 ■重锚</span>
                    </div>
                  </div>
                  {bars.length > 0 ? (
                    <div className="border border-border p-1">
                      <CandleChart candles={bars} markers={markers} overlays={overlays} height={230} />
                    </div>
                  ) : (
                    <div className="flex h-20 items-center justify-center border border-dashed border-border text-[11px] text-muted-foreground">
                      {barsLoading ? "K 线加载中…" : "K 线暂不可用（交易所数据获取失败）"}
                    </div>
                  )}
                </div>

                <ExecutorTradeTabs executorId={current.id} />

                <div>
                  <div className="section-label mb-2">信号流水</div>
                  {logs.length > 0 ? (
                    <Table>
                      <TableHeader>
                        <TableRow className="border-border hover:bg-transparent">
                          <TableHead className="text-[10px]">时间</TableHead>
                          <TableHead className="text-[10px]">动作</TableHead>
                          <TableHead className="text-[10px] text-right">止损</TableHead>
                          <TableHead className="text-[10px] text-right">斜率</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {logs.map((lg) => {
                          const a = ACTION_LABEL[lg.action] ?? { label: lg.action, cls: "text-muted-foreground" };
                          const isNew = lg.id > (seenAtOpen.current[current.id] ?? 0);
                          const ex = lg.detail?.explain as SignalExplain | undefined;
                          const err = typeof lg.detail?.error === "string" ? lg.detail.error : null;
                          const expanded = expandedLog === lg.id;
                          return (
                            <Fragment key={lg.id}>
                              <TableRow
                                className={`cursor-pointer border-border/60 hover:bg-panel ${isNew ? "bg-primary/5" : ""}`}
                                onClick={() => setExpandedLog(expanded ? null : lg.id)}>
                                <TableCell className="num py-1.5 text-[11px] text-muted-foreground">
                                  {isNew && <span className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-primary" />}
                                  {ts(lg.bar_time ?? lg.created_at)}
                                </TableCell>
                                <TableCell className={`py-1.5 text-[11px] ${a.cls}`}>{a.label}</TableCell>
                                <TableCell className="num py-1.5 text-right text-[11px]">{px(lg.stop)}</TableCell>
                                <TableCell className={`num py-1.5 text-right text-[11px] ${pnlClass(lg.slope)}`}>{num(lg.slope, 1)}</TableCell>
                              </TableRow>
                              {expanded && (
                                <TableRow className="border-border/60 bg-panel/60 hover:bg-panel/60">
                                  <TableCell colSpan={4} className="py-2">
                                    {err ? (
                                      <div className="text-[10px] text-warn">{err}</div>
                                    ) : (
                                      <div className="space-y-1.5">
                                        <SizingDetails data={lg.detail?.sizing as Sizing | undefined} />
                                        {ex?.reason && <div className="text-[10px]">{ex.reason}</div>}
                                        <div className="num flex flex-wrap gap-x-4 gap-y-0.5 text-[10px] text-muted-foreground">
                                          {typeof lg.detail?.close === "number" && <span>收盘 {px(lg.detail.close)}</span>}
                                          {lg.atr != null && <span>ATR {px(lg.atr)}</span>}
                                          {ex?.ema != null && <span>EMA {px(ex.ema)}</span>}
                                          {ex?.dist_atr != null && <span>距 EMA {ex.dist_atr > 0 ? "+" : ""}{num(ex.dist_atr, 1)} ATR</span>}
                                          {lg.qty != null && <span>数量 {num(lg.qty, 4)}</span>}
                                        </div>
                                      </div>
                                    )}
                                  </TableCell>
                                </TableRow>
                              )}
                            </Fragment>
                          );
                        })}
                      </TableBody>
                    </Table>
                  ) : (
                    <div className="flex h-20 items-center justify-center border border-dashed border-border text-[11px] text-muted-foreground">
                      暂无流水（启动后每根 bar 收盘落一条）
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
