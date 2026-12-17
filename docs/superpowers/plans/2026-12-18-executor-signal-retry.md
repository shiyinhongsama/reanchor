# Executor Signal Retry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 普通收盘任务失败后，在同一已收盘 K 线周期内每 5 分钟补检一次，包含首次执行最多 3 次，并保证重启恢复、串行执行和真实订单安全。

**Architecture:** 新增无副作用的补检策略模块，负责计算信号周期与持久化状态；现有 `live_runner.tick` 继续作为唯一交易状态机入口，通过 `is_retry` 区分正常与补检调用。`LiveRunner` 使用一次性 DateTrigger 调度补检，并为主任务和补检任务提供同一执行器级异步锁。

**Tech Stack:** Python 3.12、FastAPI、APScheduler AsyncIOScheduler/DateTrigger、SQLAlchemy asyncio、Pandas、现有脚本式测试。

## Global Constraints

- 设计依据：`docs/superpowers/specs/2026-12-18-executor-signal-retry-design.md`。
- 只有普通异常允许补检；`ProtectionError`、paused、持仓冲突、真实保护委托不确定均禁止补检。
- 固定补检间隔 300 秒；包括首次执行在内最多 3 次，沿用现有 `consecutive_failures >= 3` 熔断。
- 每次补检重新执行持仓预检和 `compute_signal`，不得复用旧信号。
- 真实开仓只发一次；不改下单取整、杠杆、止损替换或紧急平仓代码。
- 所有订单测试只用 FakeAdapter/FakeEx；禁止运行 `scripts/live_smoke.py --confirm-real`。
- 测试换适配器时同步替换模块级 `SessionLocal`，避免污染开发数据库。
- 未经用户明确要求，不执行 git commit 或 git push。

---

### Task 1: 补检周期与持久化状态计算

**Files:**
- Create: `backend/app/services/executor_retry.py`
- Modify: `backend/tests/test_live_runner.py`

**Interfaces:**
- Produces: `closed_bar_open_at(timeframe: str, now: datetime) -> datetime`
- Produces: `build_retry_state(previous: dict | None, timeframe: str, error: str, now: datetime) -> dict`
- `build_retry_state` 返回 `bar_open_time`、`next_retry_at`、`failed_attempts`、`last_error` 四个字段，时间均为 UTC ISO 8601。

- [x] **Step 1: 写失败测试**

在 `test_live_runner.py` 增加：

```python
from app.services import executor_retry as retry_policy


def test_retry_policy():
    now = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)
    assert retry_policy.closed_bar_open_at("1d", now) == datetime(
        2026, 12, 17, 0, 0, tzinfo=timezone.utc)
    assert retry_policy.closed_bar_open_at("1w", now) == datetime(
        2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    first = retry_policy.build_retry_state(None, "1d", "network down", now)
    assert first["bar_open_time"] == "2026-12-17T00:00:00+00:00"
    assert first["next_retry_at"] == "2026-12-18T02:05:00+00:00"
    assert first["failed_attempts"] == 1
    second = retry_policy.build_retry_state(first, "1d", "still down", now)
    assert second["failed_attempts"] == 2
    assert second["last_error"] == "still down"
    old = dict(first, bar_open_time="2026-12-16T00:00:00+00:00",
               failed_attempts=2)
    assert retry_policy.build_retry_state(old, "1d", "new bar", now)[
        "failed_attempts"] == 1
```

- [x] **Step 2: 验证测试先失败**

Run: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py`
Expected: `ModuleNotFoundError: No module named 'app.services.executor_retry'`。

- [x] **Step 3: 实现纯函数模块**

```python
"""执行器补检的纯时间/状态策略；不访问数据库、调度器或交易所。"""
from datetime import datetime, timedelta, timezone

from ..domain.timeframes import timeframe_ms

RETRY_DELAY_S = 300


def _utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("now 必须带时区")
    return now.astimezone(timezone.utc)


def closed_bar_open_at(timeframe: str, now: datetime) -> datetime:
    now = _utc(now)
    if timeframe == "1w":
        current_open = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        return current_open - timedelta(weeks=1)
    tf_ms = timeframe_ms(timeframe)
    now_ms = int(now.timestamp() * 1000)
    open_ms = (now_ms // tf_ms - 1) * tf_ms
    return datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)


def build_retry_state(previous: dict | None, timeframe: str,
                      error: str, now: datetime) -> dict:
    now = _utc(now)
    bar = closed_bar_open_at(timeframe, now).isoformat()
    same_bar = previous and previous.get("bar_open_time") == bar
    attempts = int(previous.get("failed_attempts", 0)) + 1 if same_bar else 1
    return {
        "bar_open_time": bar,
        "next_retry_at": (now + timedelta(seconds=RETRY_DELAY_S)).isoformat(),
        "failed_attempts": attempts,
        "last_error": error,
    }
```

- [x] **Step 4: 验证当前测试通过**

Run: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py`
Expected: `live runner tests passed`。

### Task 2: 将补检状态接入唯一交易状态机

**Files:**
- Modify: `backend/app/services/live_runner.py:166-326`
- Modify: `backend/tests/test_live_runner.py`
- Modify: `backend/tests/test_live_safety.py`

**Interfaces:**
- Consumes: Task 1 的 `closed_bar_open_at` 与 `build_retry_state`。
- Produces: `tick(executor_id: str, is_retry: bool = False) -> dict | None`；现有单参数调用保持兼容。
- 普通失败结果增加 `retry_at: str | None`；成功流水 detail 在补检时增加 `retry_attempt` 与 `retry_of`。

- [x] **Step 1: 写状态机失败测试**

在现有测试中使用 FakeAdapter 和临时数据库覆盖：

```python
async def test_retry_after_transient_failure(eid):
    original = svc.compute_signal
    calls = 0

    async def flaky(s, executor_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary market outage")
        return _sig(entry_signal=1, suggested_qty=0.5, suggested_stop=99.0)

    svc.compute_signal = flaky
    try:
        failed = await lr.tick(eid)
        assert failed["action"] == "error"
        assert failed["retry_at"] is not None
        retried = await lr.tick(eid, is_retry=True)
        assert retried["action"] == "open"
        assert calls == 2
        async with Session() as s:
            model = await s.get(ExecutorModel, eid)
            assert model.state.get("retry") is None
            assert model.state["position"]["qty"] == 0.5
            assert model.state["consecutive_failures"] == 0
    finally:
        svc.compute_signal = original
```

另加保护边界：补检时周期已变化直接返回 `None`；信号消失返回 `hold` 且不开仓；`ProtectionError` 不写 `retry`；连续第三次普通错误保持 `circuit_break` 且无 `retry_at`。

- [x] **Step 2: 验证新增断言失败**

Run: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py`
Expected: `tick() got an unexpected keyword argument 'is_retry'` 或 `retry_at` 缺失。

- [x] **Step 3: 实现最小状态机改动**

- 将现有交易主体保留在 `_tick_unlocked(executor_id, is_retry=False)`，新增公共 `tick` 获取执行器级锁后调用主体。
- 主任务和补检任务共用：

```python
_TICK_LOCKS: dict[str, asyncio.Lock] = {}


async def tick(executor_id: str, is_retry: bool = False) -> dict | None:
    lock = _TICK_LOCKS.setdefault(executor_id, asyncio.Lock())
    async with lock:
        return await _tick_unlocked(executor_id, is_retry=is_retry)
```

- 补检入口校验 running、`state.retry` 和 `closed_bar_open_at(m.timeframe, now)`；周期不同则清除旧 retry 并返回 `None`。
- `_record_failure` 仅对非保护错误且 `fails < 3` 写入 `build_retry_state(...)`，否则移除 retry；日志 detail 增加 `retry_at`、`failed_attempts`、`bar_open_time`。
- 成功路径执行 `state.pop("retry", None)`；补检成功日志写入 `retry_attempt=failed_attempts + 1` 和 `retry_of=bar_open_time`。
- 保留现有 `compute_signal` 后 running 状态复核、真实开仓保护及所有订单代码。

- [x] **Step 4: 运行交易安全回归**

Run:

```bash
cd backend
PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py
PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_safety.py
PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_execution_protection.py
PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_real_orders.py
```

Expected: 四组均输出各自 `passed`，无真实网络订单。

### Task 3: 一次性补检调度、重启恢复与任务去重

**Files:**
- Modify: `backend/app/services/live_runner.py:329-378`
- Modify: `backend/tests/test_live_runner.py`

**Interfaces:**
- Produces: `LiveRunner._add_retry(executor_id: str, retry: dict, now: datetime | None = None) -> None`
- Produces: `LiveRunner._remove_retry(executor_id: str) -> None`
- 补检任务 ID 为 `<executor_id>:retry`，主任务 ID 保持 `<executor_id>`；`jobs()` 不为补检任务伪造额外执行器行。

- [x] **Step 1: 写调度失败测试**

使用未启动的 AsyncIOScheduler 验证任务注册，不等待真实 5 分钟：

```python
def test_retry_job_registration():
    runner = lr.LiveRunner()
    retry = {
        "bar_open_time": retry_policy.closed_bar_open_at(
            "1d", datetime.now(timezone.utc)).isoformat(),
        "next_retry_at": (datetime.now(timezone.utc) + timedelta(seconds=300)).isoformat(),
        "failed_attempts": 1,
        "last_error": "temporary",
    }
    runner._add_retry("executor-1", retry)
    job = runner._scheduler.get_job("executor-1:retry")
    assert job is not None
    assert job.kwargs == {"is_retry": True}
    runner._remove_retry("executor-1")
    assert runner._scheduler.get_job("executor-1:retry") is None
```

另用临时数据库覆盖：running + 有效 retry 在 `start()` 后恢复；过期但同周期的 `next_retry_at` 被调整为立即执行；下一周期 retry 被清除；暂停/停止同时移除两种任务；`jobs()` 只返回主任务。

- [x] **Step 2: 验证调度测试失败**

Run: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py`
Expected: `AttributeError: 'LiveRunner' object has no attribute '_add_retry'`。

- [x] **Step 3: 实现 DateTrigger 调度**

```python
from apscheduler.triggers.date import DateTrigger


def _add_retry(self, executor_id: str, retry: dict,
               now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    run_at = datetime.fromisoformat(retry["next_retry_at"])
    if run_at <= now:
        run_at = now + timedelta(seconds=1)
    self._scheduler.add_job(
        tick, trigger=DateTrigger(run_date=run_at), id=f"{executor_id}:retry",
        args=[executor_id], kwargs={"is_retry": True}, replace_existing=True,
        misfire_grace_time=60)


def _remove_retry(self, executor_id: str) -> None:
    job_id = f"{executor_id}:retry"
    if self._scheduler.get_job(job_id):
        self._scheduler.remove_job(job_id)
```

- `start()` 查询完整 ExecutorModel，恢复有效 retry；过期同周期立即补检，跨周期清除并提交。
- `sync_executor()` 对非 running 同时移除主/补检任务；对 running 按 state 恢复 retry。
- 普通失败提交后按结果安排补检；成功、保护错误和熔断移除补检任务。
- `jobs()` 跳过 `:retry` 任务，主任务 `next_run` 含义不变。

- [x] **Step 4: 验证调度与状态机测试**

Run: `cd backend && PYTHONPATH=. ./.venv/Scripts/python.exe tests/test_live_runner.py`
Expected: `live runner tests passed`，包括恢复、清除、去重与任务注册断言。

### Task 4: 文档与完整回归

**Files:**
- Modify: `AGENTS.md`
- Modify: `docs/superpowers/specs/2026-12-18-executor-signal-retry-design.md`

**Interfaces:**
- Consumes: Tasks 1-3 的最终实际行为。
- Produces: 与实现一致的运行说明和已验证设计状态。

- [x] **Step 1: 更新项目说明**

在 AGENTS.md 的真实下单安全闸后补充：普通错误同周期每 300 秒补检、总失败三次熔断、保护错误立即暂停、补检与主任务共用执行器锁、重启恢复有效 retry。设计文档状态改为“已实现并验证”，不保留与未来实现相矛盾的描述。

- [x] **Step 2: 运行全部后端测试**

Run:

```bash
cd backend
set -e
count=0
for f in tests/test_*.py; do
  PYTHONPATH=. ./.venv/Scripts/python.exe "$f" >/tmp/reanchor-test.log 2>&1 || {
    cat /tmp/reanchor-test.log
    exit 1
  }
  count=$((count+1))
done
cat /tmp/reanchor-test.log
echo "BACKEND_TEST_GROUPS=$count"
```

Expected: `BACKEND_TEST_GROUPS=24`，所有组通过。

- [x] **Step 3: 运行前端与差异检查**

Run:

```bash
cd frontend
npm run build
npx eslint src/pages/ExecutorsPage.tsx
python tests/responsive_layout.py
python tests/executor_signal_refresh.py
cd ..
git diff --check
git status --short --branch
git diff --stat
```

Expected: 构建与浏览器测试通过；`git diff --check` 无错误；状态仅包含本功能的设计、计划、实现和测试文件。

- [x] **Step 4: 最终安全复核**

确认 `_open_protected`、`_set_stop_checked`、`_close_checked`、Gate `place_order` 和 `_to_contracts` 没有被本功能改写；没有真实下单命令、凭证或数据库文件进入差异。未经用户另行要求，不提交、不推送。
