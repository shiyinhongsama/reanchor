import type { ChartOverlay } from "@/components/CandleChart";
import type { ExecutorBar } from "./api";

type ExecutorChartConfig = {
  strategy_name: string;
  params: Record<string, number | string>;
};

function points(bars: ExecutorBar[], key: "ma" | "ma_offset") {
  return bars.flatMap((bar) => {
    const value = bar[key];
    return typeof value === "number" && Number.isFinite(value)
      ? [{ t: bar.t, v: value }]
      : [];
  });
}

export function executorChartOverlays(
  executor: ExecutorChartConfig,
  bars: ExecutorBar[],
): ChartOverlay[] {
  const kind = String(executor.params.ma_type ?? "ema").toUpperCase();
  const period = Number(executor.params.ema_n ?? (executor.strategy_name === "ema_trend_v1" ? 20 : 15));
  const defaultShift = executor.strategy_name === "ema_pullback_v1" ? 8 : 5;
  const shift = Number(executor.params.slope_k ?? defaultShift);
  const name = `${kind}${period}`;
  return [
    { name, color: "#22d3ee", points: points(bars, "ma") },
    { name: `${name} · ${shift} 根前`, color: "#fbbf24", points: points(bars, "ma_offset") },
  ];
}
