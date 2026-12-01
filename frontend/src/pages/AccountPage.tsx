import { useCallback, useEffect, useState, type ReactNode } from "react";
import { KeyRound, RefreshCw, ShieldCheck, WalletCards } from "lucide-react";
import { api, type AccountSnapshot } from "@/lib/api";
import { num, pnlClass, px, ts } from "@/lib/format";
import Metric from "@/components/Metric";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

function usdt(v: number | null | undefined): string {
  return v == null ? "—" : `${num(v, 2)} USDT`;
}

function price(v: number): string {
  return v > 0 ? px(v) : "—";
}

function PositionField({ label, children, className = "" }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className="min-w-0">
      <div className="section-label">{label}</div>
      <div className={`num mt-1 break-words text-[11px] ${className}`}>{children}</div>
    </div>
  );
}

export default function AccountPage() {
  const [data, setData] = useState<AccountSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.liveAccount());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 30_000);
    return () => clearInterval(id);
  }, [load]);

  const account = data?.account;
  const positions = data?.positions ?? [];
  const totalPositionPnl = positions.reduce((sum, p) => sum + p.unrealised_pnl, 0);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-3 sm:p-4">
      <div className="flex flex-wrap items-center gap-2.5">
        <span className="section-label">ACCOUNT / 账户与持仓</span>
        <Badge variant="outline" className="h-5 rounded-sm px-1.5 text-[10px] font-normal">
          Gate · USDT 永续
        </Badge>
        {data && (
          <Badge variant="outline"
            className={`h-5 rounded-sm px-1.5 text-[10px] font-normal ${data.sandbox ? "border-amber-500/40 text-amber-400" : "border-up/40 text-up"}`}>
            {data.sandbox ? "测试网" : "正式网"}
          </Badge>
        )}
        <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
          <ShieldCheck size={12} className="text-primary" /> 只读查询
        </span>
        {data && <span className="num text-[10px] text-muted-foreground">更新于 {ts(data.as_of)} UTC</span>}
        <Button size="sm" variant="outline" className="ml-auto h-8 text-xs" onClick={load} disabled={loading}>
          <RefreshCw size={12} className={`mr-1 ${loading ? "animate-spin" : ""}`} /> 刷新
        </Button>
      </div>

      {error && (
        <div className="border border-down/40 bg-down/10 px-3 py-2 text-[11px] leading-relaxed text-down">
          {error}。请检查 Gate API 的合约读取权限；此页面不会发起任何交易。
        </div>
      )}

      {data && !data.configured ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-md border border-dashed border-border bg-card/40 p-6 text-center sm:p-8">
          <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full border border-primary/30 bg-primary/10 text-primary">
            <KeyRound size={22} />
          </div>
          <h2 className="text-sm font-medium">尚未配置 Gate API 凭证</h2>
          <p className="mt-2 max-w-md text-xs leading-5 text-muted-foreground">
            点击右上角设置，填入具有合约读取权限的 API Key 与 Secret。保存后回到本页刷新即可；查看账户不需要开启实盘总开关。
          </p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
            <Metric label="账户权益" value={account ? num(account.equity, 2) : "—"}
              hint={account ? `${account.currency} · 含未实现盈亏` : "读取中"} />
            <Metric label="可用余额" value={account ? num(account.available, 2) : "—"}
              hint={account?.currency ?? "USDT"} />
            <Metric label="未实现盈亏" value={account ? `${account.unrealised_pnl >= 0 ? "+" : ""}${num(account.unrealised_pnl, 2)}` : "—"}
              tone={account ? (account.unrealised_pnl > 0 ? "up" : account.unrealised_pnl < 0 ? "down" : "plain") : "plain"}
              hint={account?.currency ?? "USDT"} />
            <Metric label="持仓保证金" value={account ? num(account.position_margin, 2) : "—"}
              hint={account?.currency ?? "USDT"} />
            <Metric label="委托保证金" value={account ? num(account.order_margin, 2) : "—"}
              hint={account?.currency ?? "USDT"} />
            <Metric label="钱包余额" value={account ? num(account.wallet_balance, 2) : "—"}
              hint="不含未实现盈亏" />
          </div>

          <div className="rounded-md border border-border bg-card">
            <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2.5">
              <WalletCards size={14} className="text-primary" />
              <span className="section-label">POSITIONS / 实际持仓</span>
              <span className="text-[10px] text-muted-foreground">{positions.length} 个合约</span>
              {positions.length > 0 && (
                <span className={`num w-full text-[11px] sm:ml-auto sm:w-auto ${pnlClass(totalPositionPnl)}`}>
                  合计浮盈 {totalPositionPnl >= 0 ? "+" : ""}{num(totalPositionPnl, 2)} USDT
                </span>
              )}
            </div>

            <div data-desktop-table="account" className="hidden md:block">
              <Table>
                <TableHeader>
                  <TableRow className="border-border hover:bg-transparent">
                    <TableHead className="text-[10px]">合约</TableHead>
                    <TableHead className="text-[10px]">方向</TableHead>
                    <TableHead className="text-right text-[10px]">数量（张）</TableHead>
                    <TableHead className="text-right text-[10px]">名义价值</TableHead>
                    <TableHead className="text-right text-[10px]">开仓均价</TableHead>
                    <TableHead className="text-right text-[10px]">标记价格</TableHead>
                    <TableHead className="text-right text-[10px]">未实现盈亏</TableHead>
                    <TableHead className="text-right text-[10px]">杠杆</TableHead>
                    <TableHead className="text-right text-[10px]">强平价格</TableHead>
                    <TableHead className="text-right text-[10px]">保证金</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {positions.map((p) => (
                    <TableRow key={`${p.contract}-${p.side}`} className="border-border/60 hover:bg-panel">
                      <TableCell className="py-2 text-[11px] font-bold">{p.contract}</TableCell>
                      <TableCell className="py-2">
                        <span className={`inline-flex rounded-sm border px-1.5 py-0.5 text-[10px] ${p.side === "long" ? "border-up/30 bg-up/10 text-up" : "border-down/30 bg-down/10 text-down"}`}>
                          {p.side === "long" ? "做多" : "做空"}
                        </span>
                      </TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">{num(Math.abs(p.size), 0)}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">{usdt(p.value)}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">{price(p.entry_price)}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px]">{price(p.mark_price)}</TableCell>
                      <TableCell className={`num py-2 text-right text-[11px] font-medium ${pnlClass(p.unrealised_pnl)}`}>
                        {p.unrealised_pnl >= 0 ? "+" : ""}{num(p.unrealised_pnl, 2)}
                      </TableCell>
                      <TableCell className="num py-2 text-right text-[11px] text-muted-foreground">
                        {p.leverage === 0
                          ? `全仓${p.cross_leverage_limit > 0 ? ` · ${num(p.cross_leverage_limit, 0)}x` : ""}`
                          : `${num(p.leverage, 0)}x`}
                      </TableCell>
                      <TableCell className="num py-2 text-right text-[11px] text-muted-foreground">{price(p.liq_price)}</TableCell>
                      <TableCell className="num py-2 text-right text-[11px] text-muted-foreground">{usdt(p.margin)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>

            <div data-mobile-list="account" className="divide-y divide-border md:hidden">
              {positions.map((p) => (
                <div key={`${p.contract}-${p.side}`} data-mobile-item className="space-y-3 p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold">{p.contract}</span>
                    <span className={`inline-flex rounded-sm border px-1.5 py-0.5 text-[10px] ${p.side === "long" ? "border-up/30 bg-up/10 text-up" : "border-down/30 bg-down/10 text-down"}`}>
                      {p.side === "long" ? "做多" : "做空"}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-x-3 gap-y-3">
                    <PositionField label="数量（张）">{num(Math.abs(p.size), 0)}</PositionField>
                    <PositionField label="名义价值">{usdt(p.value)}</PositionField>
                    <PositionField label="开仓均价">{price(p.entry_price)}</PositionField>
                    <PositionField label="标记价格">{price(p.mark_price)}</PositionField>
                    <PositionField label="未实现盈亏" className={pnlClass(p.unrealised_pnl)}>
                      {p.unrealised_pnl >= 0 ? "+" : ""}{num(p.unrealised_pnl, 2)}
                    </PositionField>
                    <PositionField label="杠杆">
                      {p.leverage === 0
                        ? `全仓${p.cross_leverage_limit > 0 ? ` · ${num(p.cross_leverage_limit, 0)}x` : ""}`
                        : `${num(p.leverage, 0)}x`}
                    </PositionField>
                    <PositionField label="强平价格">{price(p.liq_price)}</PositionField>
                    <PositionField label="保证金">{usdt(p.margin)}</PositionField>
                  </div>
                </div>
              ))}
            </div>

            {positions.length === 0 && (
              <div className="flex h-36 items-center justify-center text-center text-xs text-muted-foreground">
                {loading && !data ? "正在读取 Gate 账户…" : "当前无实际持仓"}
              </div>
            )}
          </div>

          <div className="flex flex-col gap-1 text-[10px] leading-4 text-muted-foreground sm:flex-row sm:flex-wrap sm:justify-between sm:gap-2">
            <span>数据直接来自 Gate 私有只读接口，与执行器本地账面状态无关。</span>
            <span>每 30 秒自动刷新 · 数量单位为合约张数 · 权益 = 钱包余额 + 未实现盈亏</span>
          </div>
        </>
      )}
    </div>
  );
}
