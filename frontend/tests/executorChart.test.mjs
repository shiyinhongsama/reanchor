import test from "node:test";
import assert from "node:assert/strict";
import { executorChartOverlays } from "../src/lib/executorChart.ts";

const executor = {
  strategy_name: "ema_trend_v1",
  params: { ma_type: "dema", ema_n: 15, slope_k: 4 },
};
const bars = [
  { t: "2026-12-01T00:00:00Z", o: 1, h: 2, l: 0.5, c: 1.5, ma: null, ma_offset: null },
  { t: "2026-12-02T00:00:00Z", o: 1, h: 2, l: 0.5, c: 1.5, ma: 101, ma_offset: 99 },
  { t: "2026-12-03T00:00:00Z", o: 1, h: 2, l: 0.5, c: 1.5, ma: 103, ma_offset: 100 },
];

test("执行器均线使用真实参数并过滤预热空值", () => {
  const overlays = executorChartOverlays(executor, bars);
  assert.deepEqual(overlays.map((line) => line.name), ["DEMA15", "DEMA15 · 4 根前"]);
  assert.deepEqual(overlays.map((line) => line.color), ["#22d3ee", "#fbbf24"]);
  assert.deepEqual(overlays[0].points, [
    { t: bars[1].t, v: 101 }, { t: bars[2].t, v: 103 },
  ]);
  assert.deepEqual(overlays[1].points, [
    { t: bars[1].t, v: 99 }, { t: bars[2].t, v: 100 },
  ]);
});

test("趋势策略缺少显式参数时使用模板默认值", () => {
  const overlays = executorChartOverlays({ strategy_name: "ema_trend_v1", params: {} }, []);
  assert.deepEqual(overlays.map((line) => line.name), ["EMA20", "EMA20 · 5 根前"]);
});
