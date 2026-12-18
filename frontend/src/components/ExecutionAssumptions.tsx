import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export const defaults = { reversal: false, funding: "0" };

export function executionLabel(run: { allow_reversal?: boolean | null; funding_per_8h?: number }) {
  if (run.allow_reversal == null) return "旧版反手";
  const rule = run.allow_reversal ? "研究反手" : "只平仓";
  return run.funding_per_8h ? `${rule} · ${Number((run.funding_per_8h * 10000).toFixed(4))} bp/8h` : rule;
}

export function assumptions(form: typeof defaults) {
  const rate = Number(form.funding) / 10000;
  if (!Number.isFinite(rate) || Math.abs(rate) >= 1) throw new Error("每 8 小时资金费率绝对值须小于 10000 bp");
  return { allow_reversal: form.reversal, funding_per_8h: rate };
}

export default function ExecutionAssumptions({ value, onChange }: {
  value: typeof defaults; onChange: (v: typeof defaults) => void;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-2 text-[10px] text-muted-foreground">
        <div className="min-w-36 flex-1 space-y-1">
          <div>同信号反向开仓</div>
          <Select value={value.reversal ? "reverse" : "close"}
            onValueChange={(v) => onChange({ ...value, reversal: v === "reverse" })}>
            <SelectTrigger aria-label="同信号反向开仓" className="h-8 w-full text-xs text-foreground"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="close">只平仓 · 实盘</SelectItem>
              <SelectItem value="reverse">允许反手 · 研究</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <label className="min-w-24 flex-1 space-y-1">
          <span className="block">资金费 bp / 8h</span>
          <Input type="number" step="any" value={value.funding} className="h-8 text-xs text-foreground"
            onChange={(e) => onChange({ ...value, funding: e.target.value })} />
        </label>
      </div>
      <p className="text-[10px] text-muted-foreground">固定费率估算，正数多付空收，0 关闭。</p>
    </div>
  );
}
