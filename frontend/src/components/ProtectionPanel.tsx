import type { Executor, Sizing } from "@/lib/api";
import { num, ts } from "@/lib/format";

const labels = {
  verified: "已核实全量止损",
  missing: "未找到匹配的全量止损，请立即核查 Gate",
  unknown: "查询失败，止损状态未知",
  stale: "巡检过期，请核查 Gate",
  mismatch: "持仓不一致，请立即核查 Gate",
};

export function SizingDetails({ data: s }: { data?: Sizing }) {
  if (!s?.basis) return null;
  const budget = s.basis * s.risk * s.vt;
  return (
    <details className="mt-2 border border-border p-3 text-[11px]">
      <summary className="cursor-pointer text-primary">开仓计算 · 成交 {num(s.notional)} USDT</summary>
      <div className="num mt-2 space-y-1 break-words leading-relaxed text-muted-foreground">
        <div>定仓权益 {s.fraction != null && s.account
          ? `${num(s.account)} × ${num(s.fraction * 100, 1)}% = `
          : s.fraction != null ? "（回退账面）" : "（账面）"}{num(s.basis)} U</div>
        <div>风险预算 {num(s.basis)} × {num(s.risk * 100, 2)}% × VT {num(s.vt, 4)} = {num(budget)} U</div>
        <div>止损距离 ATR {num(s.atr, 5)} × {s.mult} = {num(s.distance, 5)}</div>
        <div>风险定量 {num(budget, 4)} ÷ {num(s.distance, 5)} = {num(budget / s.distance, 6)}</div>
        <div>敞口上限 {num(s.basis)} × {s.cap} ÷ {num(s.price, 4)} = {num(s.basis * s.cap / s.price, 6)}</div>
        <div>取较小值 {s.suggested} · 实际 {s.qty}{s.contracts != null && `（${s.contracts} 张 × ${s.quanto}）`}</div>
        <div>成交名义价值 {s.qty} × {s.fill} = {num(s.notional, 4)} U</div>
      </div>
    </details>
  );
}

export default function ProtectionPanel({ ex, compact = false }: { ex: Executor; compact?: boolean }) {
  const p = ex.protection;
  if (!p || !ex.state.position) return null;
  const status = p.status;
  const kind = p.stop_kind === "position" ? "原生持仓止损" : "独立条件单";
  const ownershipNote = p.legacy_stop_unmanaged
    ? "旧条件单可能仍在生效，请在 Gate 核对是否有重复委托。"
    : p.managed === false && status === "verified"
      ? "此单没有执行器归属记录，重锚时不会自动撤销。"
      : null;
  const warning = p.leverage_warning && `Gate ${p.leverage}× 高于策略敞口上限 ${ex.max_leverage}×`;
  const color = status === "verified" ? "text-up" : "text-down";
  if (compact) return (
    <div className="mt-1 text-[10px]">
      <div className={color}>{status === "verified" ? kind + " · 全量覆盖" : labels[status]}</div>
      {ownershipNote && <div className="text-warn">请核对历史委托</div>}
      {warning && <div className="text-warn">{warning}</div>}
    </div>
  );
  const mode = p.mode === "cross" ? "全仓" : p.mode === "isolated" ? "逐仓" : "未知";
  return (
    <section className="space-y-2 border border-border bg-panel p-3 text-[11px]">
      <div className="flex flex-wrap justify-between gap-1 text-muted-foreground">
        <span className="section-label">Gate · 每分钟巡检</span><span>{ts(p.checked_at)} UTC</span>
      </div>
      <div className={color} role="status">{labels[status]}</div>
      {status === "verified" && (
        <div className="num break-all leading-relaxed">
          最新价 {ex.state.position.side > 0 ? "≤" : "≥"} {p.trigger} · 只减仓 {p.covered} / {p.contracts} 张
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <span className="border border-primary/40 bg-primary/5 px-1.5 text-primary">{kind}</span>
            <span className="select-all">{p.stop_id}</span>
          </div>
          <div className="mt-1 text-muted-foreground">
            {p.stop_kind === "position" ? "Gate 持仓止盈止损" : "Gate 当前委托 → 条件委托"} · 策略无固定止盈
          </div>
        </div>
      )}
      {ownershipNote && <div className="text-warn">{ownershipNote}</div>}
      {warning && <div className="border-l-2 border-warn bg-warn/10 p-2 text-warn">{warning}。策略限制名义价值，未调整 Gate 杠杆。</div>}
      {p.contracts != null && (
        <div className="grid grid-cols-2 gap-2 border-t border-border pt-2">
          {[
            ["Gate 杠杆", `${mode} · ${p.leverage || "—"}×`],
            ["策略敞口上限", `${ex.max_leverage}×`],
            ["账户权益", num(p.equity)],
            ["当前定仓权益", num(p.allocated)],
            ["仓位名义价值", num(p.value)],
            ["初始保证金", num(p.margin, 5)],
            ["占账户权益", p.equity && p.equity > 0 && p.value ? num(p.value / p.equity, 3) + "×" : "—"],
            ["占定仓权益", p.allocated && p.allocated > 0 && p.value ? num(p.value / p.allocated, 3) + "×" : "—"],
          ].map(([label, value]) => <div key={label}>
            <div className="text-[10px] text-muted-foreground">{label}</div>
            <div className="num">{value}</div>
          </div>)}
        </div>
      )}
      <div className="text-[10px] text-muted-foreground">金额单位 USDT · 巡检只读，异常需人工处理</div>
    </section>
  );
}
