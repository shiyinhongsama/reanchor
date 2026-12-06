import { useCallback, useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";
import {
  api,
  type ExecutorTrade,
  type ExecutorTradeStats,
} from "@/lib/api";
import { num, pnlClass, px, ts } from "@/lib/format";
import Metric from "@/components/Metric";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

type TradeResponse = { trades: ExecutorTrade[]; stats: ExecutorTradeStats };

function signedPnl(value: number | null | undefined): string {
  if (value == null) return "—";
  return `${value > 0 ? "+" : ""}${num(value, 2)}U`;
}

function holdingHours(stats: ExecutorTradeStats): string {
  const hours = stats.avg_holding_hours;
  if (hours == null) return "—";
  return hours >= 48 ? `${num(hours / 24, 1)} 天` : `${num(hours, 1)} 小时`;
}

function TradeRow({ trade, expanded, onToggle }: {
  trade: ExecutorTrade;
  expanded: boolean;
  onToggle: () => void;
}) {
  const isOpen = trade.status === "open";
  return (
    <div className="border-b border-border/60 last:border-b-0">
      <button
        type="button"
        aria-expanded={expanded}
        className="w-full px-2.5 py-2.5 text-left transition-colors hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        onClick={onToggle}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className={`text-[11px] font-semibold ${trade.side > 0 ? "text-up" : "text-down"}`}>
              {trade.side > 0 ? "做多" : "做空"}
            </span>
            <span className={`text-[10px] ${isOpen ? "text-primary" : "text-muted-foreground"}`}>
              {isOpen ? "持有中" : "已平仓"}
            </span>
            <span className="text-[9px] tracking-wide text-muted-foreground">
              {trade.dry_run ? "模拟" : "实盘"}{trade.backfilled ? " · 接续" : ""}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <span className={`num text-xs font-medium ${pnlClass(trade.net_pnl)}`}>
              {signedPnl(trade.net_pnl)}
            </span>
            <ChevronRight
              size={12}
              className={`text-muted-foreground transition-transform duration-200 ${expanded ? "rotate-90" : ""}`}
            />
          </div>
        </div>

        <div className="num mt-1.5 grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-2 text-[10px] text-muted-foreground">
          <span className="truncate" title={ts(trade.entry_time)}>{ts(trade.entry_time)}</span>
          <span aria-hidden="true">→</span>
          <span className="truncate text-right" title={trade.exit_time ? ts(trade.exit_time) : "持有中"}>
            {trade.exit_time ? ts(trade.exit_time) : "持有中"}
          </span>
        </div>

        <div className="mt-2 grid grid-cols-3 gap-2">
          <div>
            <div className="section-label">数量</div>
            <div className="num mt-0.5 text-[11px]">{num(trade.qty, 6)}</div>
          </div>
          <div>
            <div className="section-label">开仓均价</div>
            <div className="num mt-0.5 text-[11px]">{px(trade.entry_px)}</div>
          </div>
          <div className="text-right">
            <div className="section-label">平仓均价</div>
            <div className="num mt-0.5 text-[11px]">{px(trade.exit_px)}</div>
          </div>
        </div>
      </button>

      {expanded && (
        <div className="space-y-2 border-t border-border/50 bg-panel/60 px-2.5 py-2.5 text-[10px]">
          <div className="grid grid-cols-2 gap-x-3 gap-y-2 sm:grid-cols-4">
            <div>
              <div className="section-label">开仓手续费</div>
              <div className="num mt-0.5">{num(trade.entry_fee, 4)}U</div>
            </div>
            <div>
              <div className="section-label">平仓手续费</div>
              <div className="num mt-0.5">{trade.exit_fee == null ? "—" : `${num(trade.exit_fee, 4)}U`}</div>
            </div>
            <div>
              <div className="section-label">毛盈亏</div>
              <div className={`num mt-0.5 ${pnlClass(trade.gross_pnl)}`}>{signedPnl(trade.gross_pnl)}</div>
            </div>
            <div>
              <div className="section-label">平仓原因</div>
              <div className="mt-0.5">{trade.close_reason === "signal_exit" ? "斜率反转" : trade.close_reason ?? "—"}</div>
            </div>
          </div>
          <div className="space-y-1 text-muted-foreground">
            <div className="flex gap-2">
              <span className="shrink-0">开仓单</span>
              <span className="break-all font-mono text-foreground">{trade.entry_order_id ?? (trade.backfilled ? "历史持仓接续，无原单号" : "—")}</span>
            </div>
            <div className="flex gap-2">
              <span className="shrink-0">平仓单</span>
              <span className="break-all font-mono text-foreground">{trade.exit_order_id ?? "—"}</span>
            </div>
          </div>
          {(trade.entry_bar_time || trade.exit_bar_time) && (
            <div className="num text-muted-foreground">
              信号 bar：{ts(trade.entry_bar_time)} → {trade.exit_bar_time ? ts(trade.exit_bar_time) : "持有中"}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Performance({ stats }: { stats: ExecutorTradeStats }) {
  return (
    <div className="space-y-3 pt-1">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        <Metric
          label="已实现净利润"
          value={signedPnl(stats.realized_pnl)}
          tone={stats.realized_pnl > 0 ? "up" : stats.realized_pnl < 0 ? "down" : "plain"}
        />
        <Metric
          label="胜率"
          value={stats.win_rate == null ? "—" : `${num(stats.win_rate * 100, 1)}%`}
          hint={stats.closed_count > 0 ? `${stats.win_count} 胜 / ${stats.loss_count} 负` : "暂无已平仓交易"}
        />
        <Metric label="盈亏比" value={num(stats.profit_factor, 2)} hint="总盈利 / 总亏损" />
        <Metric label="已平仓" value={`${stats.closed_count} 笔`} hint={`${stats.open_count} 笔持有中`} />
        <Metric label="总手续费" value={`${num(stats.total_fees, 4)}U`} />
        <Metric label="平均持仓" value={holdingHours(stats)} />
      </div>

      <div className="grid grid-cols-2 border border-border">
        <div className="border-r border-border px-3 py-2.5">
          <div className="section-label">做多</div>
          <div className="num mt-1 text-[11px] text-muted-foreground">{stats.long_count} 笔</div>
          <div className={`num mt-1 text-sm font-medium ${pnlClass(stats.long_pnl)}`}>{signedPnl(stats.long_pnl)}</div>
        </div>
        <div className="px-3 py-2.5 text-right">
          <div className="section-label">做空</div>
          <div className="num mt-1 text-[11px] text-muted-foreground">{stats.short_count} 笔</div>
          <div className={`num mt-1 text-sm font-medium ${pnlClass(stats.short_pnl)}`}>{signedPnl(stats.short_pnl)}</div>
        </div>
      </div>

      <div className="grid grid-cols-3 divide-x divide-border border-y border-border py-2 text-center">
        <div>
          <div className="section-label">平均每笔</div>
          <div className={`num mt-1 text-[11px] ${pnlClass(stats.avg_pnl)}`}>{signedPnl(stats.avg_pnl)}</div>
        </div>
        <div>
          <div className="section-label">平均盈利</div>
          <div className={`num mt-1 text-[11px] ${pnlClass(stats.avg_win)}`}>{signedPnl(stats.avg_win)}</div>
        </div>
        <div>
          <div className="section-label">平均亏损</div>
          <div className={`num mt-1 text-[11px] ${pnlClass(stats.avg_loss)}`}>{signedPnl(stats.avg_loss)}</div>
        </div>
      </div>
      <p className="text-[10px] leading-relaxed text-muted-foreground">
        净盈亏已扣除开平仓手续费；持有中的交易不计入胜率。统计覆盖全部成交记录，不受交易列表 100 条展示上限影响。
      </p>
    </div>
  );
}

export default function ExecutorTradeTabs({ executorId }: { executorId: string }) {
  const [data, setData] = useState<TradeResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [expandedTrade, setExpandedTrade] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const result = await api.executorTrades(executorId);
      setData(result);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [executorId]);

  useEffect(() => {
    setData(null);
    setFailed(false);
    setExpandedTrade(null);
    load();
    const id = setInterval(() => load(true), 30_000);
    return () => clearInterval(id);
  }, [load]);

  const stats = data?.stats;
  return (
    <Tabs defaultValue="trades" className="min-w-0 gap-0">
      <TabsList className="grid h-8 w-full grid-cols-2 rounded-none border border-border bg-panel p-0">
        <TabsTrigger value="trades" className="h-7 rounded-none text-[11px] data-[state=active]:bg-card">
          交易记录{stats ? ` · ${stats.open_count + stats.closed_count}` : ""}
        </TabsTrigger>
        <TabsTrigger value="stats" className="h-7 rounded-none text-[11px] data-[state=active]:bg-card">
          绩效统计
        </TabsTrigger>
      </TabsList>
      <TabsContent value="trades" className="min-w-0">
        <div className="mt-2 border border-border">
          <div className="flex items-center justify-between border-b border-border bg-panel px-2.5 py-1.5 text-[9px] tracking-wide text-muted-foreground">
            <span>ROUND-TRIP / 开平仓</span>
            <span className="num">{stats ? `${stats.open_count} 持有 · ${stats.closed_count} 已平` : "—"}</span>
          </div>
          {loading && !data ? (
            <div className="flex h-24 items-center justify-center text-[11px] text-muted-foreground">成交记录加载中…</div>
          ) : failed && !data ? (
            <div className="flex h-24 items-center justify-center px-4 text-center text-[11px] text-muted-foreground">
              成交记录加载失败，30 秒后自动重试
            </div>
          ) : data?.trades.length ? (
            <div className="max-h-[420px] overflow-y-auto">
              {data.trades.map((trade) => (
                <TradeRow
                  key={trade.id}
                  trade={trade}
                  expanded={expandedTrade === trade.id}
                  onToggle={() => setExpandedTrade(expandedTrade === trade.id ? null : trade.id)}
                />
              ))}
            </div>
          ) : (
            <div className="flex h-24 items-center justify-center px-4 text-center text-[11px] text-muted-foreground">
              暂无成交记录；开仓确认后会在这里形成完整交易台账
            </div>
          )}
        </div>
        {failed && data && <div className="mt-1 text-right text-[9px] text-warn">本次刷新失败，显示上次数据</div>}
      </TabsContent>
      <TabsContent value="stats" className="min-w-0">
        {stats ? <Performance stats={stats} /> : (
          <div className="mt-2 flex h-24 items-center justify-center border border-dashed border-border text-[11px] text-muted-foreground">
            {loading ? "绩效统计加载中…" : "绩效统计暂不可用"}
          </div>
        )}
      </TabsContent>
    </Tabs>
  );
}
