# Executor MA Overlay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在执行器详情 K 线中叠加与策略斜率口径一致的当前均线和 `slope_k` 根前偏移均线。

**Architecture:** 后端扩展现有执行器 `/bars` 响应，复用策略 `prepare()` 在完整预热历史上计算 `ema` 与 `ema.shift(slope_k)`。前端通过通用 `CandleChart.overlays` 绘制两条 `LineSeries`，执行器专属的参数解释和空值映射放在独立纯函数模块中。

**Tech Stack:** FastAPI、pandas、React 19、TypeScript、lightweight-charts 5.3、Node test、Python Playwright。

## Global Constraints

- 偏移均线是 `MA[t - slope_k]`，不是百分比带或 ATR 通道。
- 复用后端 `prepare()` / `ma_series()`，不得在前端复制 EMA、SMA、WMA、DEMA、TEMA 算法。
- 只使用已收盘 K 线；进行中的最后一根必须丢弃，不用未来值填充指标。
- 不改变策略、信号、回测、下单行为；不连接真实交易所做测试，不触发真实订单。
- 手机与桌面均保留现有开平仓标记和响应式布局。
- 提交前全部后端测试及 `npm run build` 必须通过。

---

### Task 1: 后端返回当前均线与偏移均线

**Files:**
- Modify: `backend/app/api/v1/executors.py:95-132`
- Modify: `backend/app/services/executor_service.py:25-26,205`
- Test: `backend/tests/test_executor_bars.py`

**Interfaces:**
- Consumes: `STRATEGIES[strategy_name]().prepare(bars, params)` 返回含 `ema` 列的 DataFrame；`effective_params()` 合并执行器有效参数。
- Produces: `GET /api/v1/executors/{id}/bars` 的每个 bar 增加 `ma: float | null` 和 `ma_offset: float | null`；公开常量 `WARMUP_BARS = 300` 供信号与图表共用。

- [ ] **Step 1: 先把接口测试改为指标契约，并确认失败**

在 `_seed()` 中使用确定的均线参数：

```python
m = await svc.create_executor(s, ExecutorCreate(
    name="bars-test", symbol="BTCUSDT", timeframe="1d",
    strategy="ema_trend_v1",
    params={"ema_n": 5, "slope_k": 2, "ma_type": "sma"},
))
```

保留未收盘 bar 断言，并将字段与指标断言改为：

```python
assert set(first) == {"t", "o", "h", "l", "c", "ma", "ma_offset"}
closed = pd.Series(np.linspace(100, 110, 10)[:-1])
expected_ma = closed.rolling(5).mean()
expected_offset = expected_ma.shift(2)
for i, bar in enumerate(bars):
    for key, series in (("ma", expected_ma), ("ma_offset", expected_offset)):
        if pd.isna(series.iloc[i]):
            assert bar[key] is None
        else:
            assert np.isclose(bar[key], series.iloc[i]), (i, key, bar[key])

limited = client.get(f"/api/v1/executors/{ex_id}/bars?limit=5")
assert limited.status_code == 200
assert len(limited.json()["bars"]) == 5
assert limited.json()["bars"][-1]["t"] == last["t"]
```

Run: `cd backend && PYTHONPATH=. .venv/Scripts/python tests/test_executor_bars.py`

Expected: FAIL，实际 bar 缺少 `ma` / `ma_offset`。

- [ ] **Step 2: 公开统一预热常量**

在 `executor_service.py` 中把 `_WARMUP_BARS = 300` 改为：

```python
# 信号与图表共用的预热 bar 数（覆盖 EMA200 + slope_k + ATR + 波动率回看）
WARMUP_BARS = 300
```

并把 `compute_signal()` 中的读取改为：

```python
since_ms = now_ms - WARMUP_BARS * tf_ms
```

- [ ] **Step 3: 在现有 bars 接口中计算指标**

在 `executors.py` 增加：

```python
from ...services.backtest_runner import STRATEGIES
```

将拉取起点改为：

```python
since_ms = now_ms - (limit + svc.WARMUP_BARS + 5) * tf_ms
```

丢弃未收盘 bar 后、截取和序列化前加入：

```python
strat_cls = STRATEGIES[m.strategy_name]
params = svc.effective_params(strat_cls, m.params)
prepared = strat_cls().prepare(bars, params)
prepared["ma_offset"] = prepared["ema"].shift(int(params["slope_k"]))
bars = prepared.tail(limit)


def optional_number(value):
    return None if pd.isna(value) else round(float(value), 8)
```

输出字典在 `c` 后增加：

```python
"ma": optional_number(r.ema),
"ma_offset": optional_number(r.ma_offset),
```

删除原来的 `bars = bars.tail(limit)`，避免重复截断。保持现有 404、502 和空数组分支不变。

- [ ] **Step 4: 跑接口测试和信号隔离回归**

Run: `cd backend && PYTHONPATH=. .venv/Scripts/python tests/test_executor_bars.py`

Expected: `executor bars api tests passed`。

Run: `cd backend && PYTHONPATH=. .venv/Scripts/python tests/test_executors.py`

Expected: 既有执行器测试全部通过，确认重命名预热常量未影响信号计算。

- [ ] **Step 5: 提交后端独立改动**

```bash
git add backend/app/api/v1/executors.py backend/app/services/executor_service.py backend/tests/test_executor_bars.py
git commit -m "feat: 返回执行器均线指标"
```

---

### Task 2: 通用叠线组件与执行器图表接入

**Files:**
- Modify: `frontend/src/components/CandleChart.tsx`
- Modify: `frontend/src/lib/api.ts:240-263,490-492`
- Create: `frontend/src/lib/executorChart.ts`
- Modify: `frontend/src/pages/ExecutorsPage.tsx`
- Test: `frontend/tests/executorChart.test.mjs`

**Interfaces:**
- Consumes: Task 1 的 `ma` / `ma_offset` 字段。
- Produces: `ChartOverlay = {name: string; color: string; points: {t: string; v: number}[]}`；`executorChartOverlays(executor, bars): ChartOverlay[]`；`CandleChart` 新增可选 `overlays?: ChartOverlay[]`。

- [ ] **Step 1: 编写纯函数失败测试**

创建 `frontend/tests/executorChart.test.mjs`：

```javascript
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
```

Run: `cd frontend && node --test tests/executorChart.test.mjs`

Expected: FAIL，提示无法找到 `executorChart.ts`。

- [ ] **Step 2: 扩展 API 类型**

在 `api.ts` 的 `Executor` 前加入：

```typescript
export interface ExecutorBar {
  t: string;
  o: number;
  h: number;
  l: number;
  c: number;
  ma?: number | null;
  ma_offset?: number | null;
}
```

把 `executorBars` 返回类型改为：

```typescript
req<{ bars: ExecutorBar[] }>(`/executors/${id}/bars?limit=${limit}`)
```

- [ ] **Step 3: 实现执行器叠线纯函数**

创建 `frontend/src/lib/executorChart.ts`：

```typescript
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
  const period = Number(executor.params.ema_n ?? 20);
  const defaultShift = executor.strategy_name === "ema_pullback_v1" ? 8 : 5;
  const shift = Number(executor.params.slope_k ?? defaultShift);
  const name = `${kind}${period}`;
  return [
    { name, color: "#22d3ee", points: points(bars, "ma") },
    { name: `${name} · ${shift} 根前`, color: "#fbbf24", points: points(bars, "ma_offset") },
  ];
}
```

Run: `cd frontend && node --test tests/executorChart.test.mjs`

Expected: 2/2 PASS。`ChartOverlay` 和 `ExecutorBar` 都是类型导入，Node 运行测试时会将其擦除；若失败，按断言修正实现字段名而不改测试期望。

- [ ] **Step 4: 为 CandleChart 增加通用 LineSeries 支持**

在 `CandleChart.tsx` 导入 `LineSeries`，并增加：

```typescript
export interface ChartOverlay {
  name: string;
  color: string;
  points: { t: string; v: number }[];
}
```

组件签名改为：

```typescript
export default function CandleChart({ candles, markers, overlays = [], height = 420 }:
  { candles: Candle[]; markers: TradeMarker[]; overlays?: ChartOverlay[]; height?: number }) {
```

在现有 `key` 后拼接：

```typescript
const overlayKey = overlays.map((line) =>
  `${line.name}:${line.color}:${line.points.length}:${line.points.at(-1)?.t ?? ""}:${line.points.at(-1)?.v ?? ""}`
).join("|");
const chartKey = `${key}:${overlayKey}`;
```

蜡烛 `setData()` 后为每条叠线添加：

```typescript
for (const overlay of overlays) {
  const line = chart.addSeries(LineSeries, {
    color: overlay.color,
    lineWidth: 2,
    priceLineVisible: false,
    lastValueVisible: false,
  });
  line.setData(overlay.points.map((point) => ({ time: toTs(point.t), value: point.v })));
}
```

effect 依赖从 `[key]` 改为 `[chartKey]`，保留原 ESLint 注释。没有 `overlays` 时行为与原来一致。

- [ ] **Step 5: 在执行器详情接入叠线和响应式图例**

从 `api.ts` 导入 `type ExecutorBar`，并新增：

```typescript
import { executorChartOverlays } from "@/lib/executorChart";
```

把 bars 状态改为 `useState<ExecutorBar[]>([])`。在 `markers` 计算后加入：

```typescript
const overlays = current ? executorChartOverlays(current, bars) : [];
```

将 K 线标题区域改为可换行布局，并在现有标记说明前渲染：

```tsx
{overlays.map((line) => (
  <span key={line.name} style={{ color: line.color }}>━ {line.name}</span>
))}
```

传入图表：

```tsx
<CandleChart candles={bars} markers={markers} overlays={overlays} height={230} />
```

- [ ] **Step 6: 跑前端测试和构建**

Run: `cd frontend && node --test tests/executorChart.test.mjs`

Expected: 2/2 PASS。

Run: `cd frontend && npm run build`

Expected: TypeScript 与 Vite 构建成功；只允许已有的 chunk 大小提示。

- [ ] **Step 7: 提交前端独立改动**

```bash
git add frontend/src/components/CandleChart.tsx frontend/src/lib/api.ts frontend/src/lib/executorChart.ts frontend/src/pages/ExecutorsPage.tsx frontend/tests/executorChart.test.mjs
git commit -m "feat: 执行器K线叠加偏移均线"
```

---

### Task 3: 端到端视觉回归与全量验证

**Files:**
- Modify: `frontend/tests/responsive_layout.py`

**Interfaces:**
- Consumes: Task 1 API 字段和 Task 2 图例文本。
- Produces: 手机与桌面执行器抽屉中两条均线的可重复 mock 数据和视觉回归证据。

- [ ] **Step 1: 将执行器 mock 改为真实策略参数并提供叠线数据**

把 `EXECUTOR["params"]` 改为：

```python
{"ema_n": 20, "slope_k": 5, "ma_type": "ema"}
```

把 `/api/v1/executors/ex-1/bars` 的返回值改为三根确定数据：

```python
return {"bars": [
    {"t": "2026-11-30T00:00:00", "o": 94_000, "h": 95_500, "l": 93_500, "c": 95_000,
     "ma": 94_500, "ma_offset": 94_200},
    {"t": "2026-11-30T04:00:00", "o": 95_000, "h": 96_000, "l": 94_700, "c": 95_500,
     "ma": 94_900, "ma_offset": 94_500},
    {"t": "2026-12-01T00:00:00", "o": 95_500, "h": 96_200, "l": 94_900, "c": 95_800,
     "ma": 95_300, "ma_offset": 94_900},
]}
```

在执行器抽屉可见断言后增加：

```python
assert await sheet.get_by_text("EMA20", exact=True).is_visible(), "缺少当前均线图例"
assert await sheet.get_by_text("EMA20 · 5 根前", exact=True).is_visible(), "缺少偏移均线图例"
```

- [ ] **Step 2: 运行响应式回归并检查截图**

Run: `cd frontend && python tests/responsive_layout.py`

Expected: `responsive layout tests passed: 5 mobile pages + desktop table`。

在桌面回归页中额外打开执行器详情并截图：

```python
await page.locator('[data-desktop-table="executors"] tbody tr').first.click()
desktop_sheet = page.locator('[data-slot="sheet-content"]')
await desktop_sheet.wait_for(state="visible")
assert await desktop_sheet.get_by_text("EMA20", exact=True).is_visible()
assert await desktop_sheet.get_by_text("EMA20 · 5 根前", exact=True).is_visible()
await page.screenshot(path=str(ROOT / "tests" / "responsive-executor-sheet-desktop.png"), full_page=True)
```

人工查看 `responsive-executor-sheet-mobile.png` 与 `responsive-executor-sheet-desktop.png`：两条图例均可见、抽屉无横向溢出、K 线和标记仍可读。截图已被 `.gitignore` 排除，不提交。

- [ ] **Step 3: 跑全部后端测试**

Run: `cd backend && for f in tests/test_*.py; do PYTHONPATH=. .venv/Scripts/python "$f" || exit 1; done`

Expected: 全部测试组通过，任何一组失败都停止并先修复。

- [ ] **Step 4: 跑全部相关前端检查和最终构建**

Run: `cd frontend && node --test tests/executorDisplay.test.mjs tests/executorChart.test.mjs`

Expected: 5/5 PASS。

Run: `cd frontend && npm run build`

Expected: 构建成功。

Run: `git diff --check`

Expected: 无空白错误；Windows 的 LF/CRLF 提示不属于失败。

- [ ] **Step 5: 提交端到端测试更新**

```bash
git add frontend/tests/responsive_layout.py
git commit -m "test: 覆盖执行器均线图表"
```

- [ ] **Step 6: 最终核对**

Run: `git status --short --branch && git log -4 --oneline`

Expected: 工作区干净；设计、后端、前端和端到端提交均可追溯。只有用户明确要求推送时才执行 `git push`。
