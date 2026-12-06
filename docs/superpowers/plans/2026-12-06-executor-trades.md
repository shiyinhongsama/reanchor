# Executor Trade Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add persistent executor round-trip trades, performance statistics, two detail tabs, and safer researched defaults for new executors.

**Architecture:** `ExecutionTradeModel` stores one row per open/closed round trip. `execution_trade_service` owns pairing and aggregate statistics; `live_runner` only supplies confirmed order/fill data. The existing executor drawer queries one combined trades+stats endpoint.

**Tech Stack:** FastAPI, SQLAlchemy async, SQLite, Pydantic, React, TypeScript, shadcn/ui Tabs, lightweight-charts.

## Global Constraints

- No real exchange calls or real orders in development/tests; use FakeAdapter/FakeEx and temporary SQLite only.
- Existing executors and their parameters are not mutated.
- Net PnL = `side * qty * (exit_px - entry_px) - entry_fee - exit_fee`.
- Statistics use all closed trades regardless of the list `limit`; open trades do not enter win rate.
- New defaults only: pullback `ema_n=15`, `slope_k=8`; executor `vol_target=1.25`; risk remains 5%, leverage cap 3.
- Do not commit or push unless the owner explicitly requests it.

---

### Task 1: Persistent trade ledger and statistics

**Files:**
- Create: `backend/app/services/execution_trade_service.py`
- Create: `backend/tests/test_executor_trades.py`
- Modify: `backend/app/infrastructure/models.py`
- Modify: `backend/app/services/executor_service.py`
- Modify: `backend/app/api/v1/executors.py`

**Interfaces:**
- Produces: `record_open(...)`, `ensure_open(...)`, `record_close(...)`, `list_trades(session, executor_id, limit=100)`.
- `list_trades` returns `{trades: list[dict], stats: dict}`; stats includes `open_count`, `closed_count`, `win_rate`, `profit_factor`, `realized_pnl`, `total_fees`, `avg_pnl`, `avg_holding_hours`, long/short counts and PnL.

- [ ] **Step 1: Write the failing service test**

```python
async def test_round_trip_and_stats():
    await create_all()
    trade = await record_open(SessionLocal(), executor_id="e1", symbol="BTCUSDT",
        side=1, qty=0.5, entry_px=100.0, entry_fee=0.025,
        entry_time=T0, entry_bar_time=T0, dry_run=True, order_id=None)
    await record_close(SessionLocal(), executor_id="e1", exit_px=110.0,
        exit_fee=0.0275, exit_time=T1, exit_bar_time=T1,
        order_id=None, reason="signal_exit")
    result = await list_trades(SessionLocal(), "e1", limit=1)
    assert result["trades"][0]["net_pnl"] == 4.4725
    assert result["stats"]["closed_count"] == 1
    assert result["stats"]["win_rate"] == 1.0
```

Add a losing short and one open trade; assert two closed trades still appear in statistics with `limit=1`, `win_rate=0.5`, correct long/short PnL and one open trade.

- [ ] **Step 2: Verify RED**

Run: `PYTHONPATH=. .venv/Scripts/python tests/test_executor_trades.py`
Expected: import failure for `execution_trade_service`.

- [ ] **Step 3: Add model and minimal service**

```python
class ExecutionTradeModel(Base):
    __tablename__ = "execution_trades"
    id = mapped_column(String(16), primary_key=True)
    executor_id = mapped_column(String(32), index=True)
    symbol = mapped_column(String(32))
    side = mapped_column(Integer)
    qty = mapped_column(Float)
    status = mapped_column(String(8), default="open", index=True)
    dry_run = mapped_column(Boolean, default=True)
    backfilled = mapped_column(Boolean, default=False)
    entry_time = mapped_column(DateTime(timezone=True))
    entry_bar_time = mapped_column(DateTime(timezone=True), nullable=True)
    entry_px = mapped_column(Float)
    entry_fee = mapped_column(Float, default=0.0)
    entry_order_id = mapped_column(String(64), nullable=True)
    exit_time = mapped_column(DateTime(timezone=True), nullable=True)
    exit_bar_time = mapped_column(DateTime(timezone=True), nullable=True)
    exit_px = mapped_column(Float, nullable=True)
    exit_fee = mapped_column(Float, nullable=True)
    exit_order_id = mapped_column(String(64), nullable=True)
    close_reason = mapped_column(String(32), nullable=True)
    gross_pnl = mapped_column(Float, nullable=True)
    net_pnl = mapped_column(Float, nullable=True)
```

`record_open` inserts and commits an open row. `ensure_open` returns the existing open row or creates a `backfilled=True` row from executor state. `record_close` calls `ensure_open` if needed, fills exit fields, computes gross/net PnL, sets `status="closed"`, and commits. `list_trades` queries descending `entry_time`, and separately aggregates every closed row.

- [ ] **Step 4: Expose endpoint and deletion cleanup**

```python
@router.get("/{executor_id}/trades")
async def executor_trades(executor_id: str, limit: int = Query(100, le=500),
                          session: AsyncSession = Depends(get_session)):
    return await trade_svc.list_trades(session, executor_id, limit)
```

Add `ExecutionTradeModel` to the models deleted by `purge_executor`.

- [ ] **Step 5: Verify GREEN**

Run: `PYTHONPATH=. .venv/Scripts/python tests/test_executor_trades.py`
Expected: `executor trade tests passed`.

### Task 2: Confirmed order data reaches the ledger

**Files:**
- Modify: `backend/app/services/live_runner.py`
- Modify: `backend/tests/test_live_runner.py`
- Modify: `backend/tests/test_execution_protection.py`

**Interfaces:**
- `_open_protected` returns actual position fields plus `order_id` and `fill_price` from the single order response.
- `record_open` receives `sig.as_of`, actual entry price/qty, fee, dry-run flag and order ID.
- `record_close` receives confirmed fill price, close order ID and `reason="signal_exit"`.

- [ ] **Step 1: Add failing integration assertions**

After the dry-run open in `test_live_runner.py`, assert one open trade at 105.0; after close, assert one closed trade whose net PnL equals `-0.0525`. In protection tests, return `id="open-1"` / `id="close-1"` from FakeAdapter and assert these IDs plus actual fills are persisted. The pre-existing-position close test must show `backfilled=True` and a null entry order ID.

- [ ] **Step 2: Verify RED**

Run: `PYTHONPATH=. .venv/Scripts/python tests/test_live_runner.py`
Expected: no trade record found.

- [ ] **Step 3: Implement the minimal runner wiring**

Capture the open order response, merge `order_id`/`fill_price` into `_open_protected`’s return, call `record_open` after the protected open succeeds, call `ensure_open` before acting on an old position, and call `record_close` only after `_close_checked` confirms the exchange is flat. Keep order retry and emergency-close logic unchanged.

- [ ] **Step 4: Verify GREEN and protection regressions**

Run:
```bash
PYTHONPATH=. .venv/Scripts/python tests/test_live_runner.py
PYTHONPATH=. .venv/Scripts/python tests/test_execution_protection.py
PYTHONPATH=. .venv/Scripts/python tests/test_real_orders.py
```
Expected: all three print their passing messages.

### Task 3: Trade history and statistics tabs

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/pages/ExecutorsPage.tsx`

**Interfaces:**
- Consumes `GET /executors/{id}/trades`.
- Produces `api.executorTrades(id, limit=100)` typed as `{trades: ExecutorTrade[]; stats: ExecutorTradeStats}`.

- [ ] **Step 1: Add API types and request**

```ts
executorTrades: (id: string, limit = 100) =>
  req<{ trades: ExecutorTrade[]; stats: ExecutorTradeStats }>(
    `/executors/${id}/trades?limit=${limit}`),
```

- [ ] **Step 2: Add drawer state and 30-second refresh**

Load trades in `openDetail`; refresh when the existing 5-second poll reaches `tick % 6 === 1`. Clear the previous executor’s trades when opening a new drawer.

- [ ] **Step 3: Add the two tabs before signal logs**

Use shadcn `Tabs`. History rows show open/closed status, side, entry/exit times and prices, quantity and net PnL; expanded rows show order IDs, fees, reason and backfill marker. Statistics show six Metric cards plus long/short summaries. Include explicit empty states and horizontal overflow for narrow screens.

- [ ] **Step 4: Build**

Run: `npm run build` in `frontend/`.
Expected: Vite production build exits 0 without TypeScript errors.

### Task 4: Researched defaults and full verification

**Files:**
- Modify: `backend/app/strategies/ema_pullback_v1.py`
- Modify: `backend/app/schemas.py`
- Modify: `backend/tests/test_executors.py`
- Modify: `backend/tests/test_engine_smoke.py`
- Modify: `frontend/src/pages/ExecutorsPage.tsx`
- Modify: `frontend/src/lib/executorChart.ts`

- [ ] **Step 1: Change the failing default assertions**

Assert a newly created default executor has EMA15/K8 and VT1.25. Change research baseline tests to pass `StrategyParams({"ema_n": 20, "slope_k": 8})` explicitly so they continue to test the original research anchor.

- [ ] **Step 2: Verify RED, then apply defaults**

Run executor tests and observe EMA20/VT0.25 assertion failures. Change only schema defaults, strategy fallback values, chart fallback EMA period, and the new-executor form VT. Do not update existing database rows.

- [ ] **Step 3: Run every backend test and frontend build**

Run all 22 `backend/tests/test_*.py` scripts sequentially with `PYTHONPATH=.` and the project venv, then `npm run build`. Expected: 22 passing scripts and a successful Vite build.

- [ ] **Step 4: Browser verification**

Start backend with the project venv and frontend on 127.0.0.1:3000. Create a temporary paused executor only if the database is a test instance; otherwise use existing data and never start it. Verify desktop and 390px mobile screenshots: two tabs, populated/empty states, no horizontal page overflow, new-executor defaults EMA15/K8/VT1.25. Confirm no live order was sent.
