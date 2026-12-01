import { pnlClass } from "@/lib/format";

/** 指标小卡：标签 + 大数字，终端密度。 */
export default function Metric({
  label, value, tone, hint,
}: {
  label: string;
  value: string;
  tone?: "up" | "down" | "plain";
  hint?: string;
}) {
  return (
    <div className="min-w-0 border border-border bg-card px-2.5 py-2.5 sm:px-3">
      <div className="section-label break-words">{label}</div>
      <div
        className={`num mt-1 break-words text-base font-medium leading-tight sm:text-lg sm:leading-none ${
          tone === "up" ? "text-up" : tone === "down" ? "text-down" : "text-foreground"
        }`}
      >
        {value}
      </div>
      {hint && <div className="mt-1 text-[10px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

export { pnlClass };
