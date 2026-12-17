# AGENTS.md — ReAnchor

合约量化交易平台：策略模板 → 执行器（持有参数配置）→ 回测 / 实盘。默认 dry-run；Gate 真实下单须显式开启总开关并配置 API key。

## 技术栈与结构

- **后端** `backend/`：FastAPI + SQLite(aiosqlite) + APScheduler，端口 8000
  - `app/strategies/` 策略模板（`ema_pullback_v1` 回归版、`ema_trend_v1` 趋势版；均线族在 `ma.py`：ema/sma/wma/dema/tema）
  - `app/services/` backtest_runner（回测/扫参/走步/定投/成本敏感性）、live_runner（执行器调度）、bars_service（K线缓存）、executor_service、market_service（大盘总览/FNG）、news_service（RSS采集聚合）、sentiment（CryptoBERT 打标，懒加载+离线缓存短路）
  - `app/api/` 路由；`app/exchange/` 交易所统一接口（ccxt，一期 gateio）
- **前端** `frontend/`：React + Vite + Tailwind + shadcn/ui + lightweight-charts v5，dev 端口 3000，`/api` 代理 8000
- 技术设计文档：`docs/technical-design.md`；策略研究论文：`docs/EMA_Slope_Trend_Strategy_Paper.pdf`

## 常用命令

```bash
# 后端（在 backend/ 下；含 torch，必须用项目 venv）
PYTHONPATH=. .venv/Scripts/python -m uvicorn app.main:app --port 8000 --log-level warning
PYTHONPATH=. python tests/<name>.py          # 单组测试，共24组

# 前端（在 frontend/ 下）
npm run dev -- --host 127.0.0.1
npm run build                                 # 提交前必跑
```

## 硬性规则（改动前必读）

1. **无前视偏差**：信号只用已收盘 K 线；初始止损必须使用信号 bar t−1 的 close/ATR，不得使用成交 bar 的 close；`pd.Timestamp(ms, unit="ms", tz="UTC")`（缺 `unit="ms"` 会把毫秒当纳秒）。
2. **测试先行**：24 组测试全绿才能提交。`test_engine_smoke` 锚定研究基线 ±3pp——改信号/仓位/止损逻辑必红，需先确认是有意变更。
3. **测试隔离**：换 FakeAdapter 的模块必须同步替换模块级 `SessionLocal`（`bt.SessionLocal = Session` 等），否则 K 线缓存污染开发库。
4. **走步验证存档**：WF 的 OOS 拼接结果自动落 `backtest_runs`，策略名带 `·WF` 后缀；OOS 段跨折不逐笔记录，笔数为 0 属正常。
5. **K线缓存**：只入库已收盘 K 线，尾部 2 根每次回拉校验；读写异常须降级为直拉，不得中断主流程。
6. **新闻/情绪管道**：RSS 源失败不阻塞其他源；CryptoBERT 加载失败降级为不打分，新闻照常年入库；模型缓存命中时置 `HF_HUB_OFFLINE=1` 短路联网检查（须在 import transformers 前）；聚合统一用朴素 UTC datetime。
7. **代理**：Gate API 直连可用；coindesk RSS 与 huggingface.co 需代理（`TP_NEWS_PROXY`），采集层直连失败自动回退代理。
8. **真实下单安全闸**：默认 dry_run；真实单必须同时满足实盘总开关开启 + API key + 按实际合约张数计算的名义价值 ≤ 正权益 × `live_max_leverage`。每个 tick 先核对本地/交易所持仓方向与数量，同 symbol 多个 running 实盘执行器冲突暂停；信号计算后须复核 running 状态。平仓一律 reduce_only 且以交易所实际持仓为准；止损先挂新并回读 id/触发价，确认后才撤旧且不得撤新单。开仓只发一次，随后核对实际持仓；止损/平仓由 runner 有限重试，平仓确认空仓才清本地状态且保留已成交订单信息；初始保护、真实重锚或平仓未确认立即 paused，记 `protection_error`，紧急平仓失败必须提示人工检查 Gate。普通错误在同一已收盘信号周期每 300 秒补检，含首次执行连续 3 次失败熔断；补检复用 tick、重新计算信号并核对持仓，与主任务共用执行器锁，重启仅恢复当前周期 retry，保护错误与人工暂停不得补检。`test_real_orders`、`test_execution_protection` 与 `test_live_safety` 全部使用 FakeEx/FakeAdapter，改下单逻辑必须先复跑。Gate 无持仓时持仓接口报 `POSITION_NOT_FOUND`（视为 None，其他异常必须上抛）；账户/持仓全走裸私有接口（ccxt 高级接口隐式 load_markets 会超时）。不得擅自运行 `scripts/live_smoke.py --confirm-real`：它使用真实资金。
9. **运行时设置**：`settings_service`（settings 表，DB 覆盖 `TP_` env，保存即生效）。secret 只写不读、留空保留原值；有 running 执行器或任何本地持仓时禁止实际切换 live/sandbox/凭证（无变化可保存，API 返回 409），避免 dry-run 与真实仓位混用；`config_transition_lock` 必须与 `update_executor` 共用以防启动竞态（仅单实例有效）；`exchange_config(sf)` 必须传入调用方模块的 `SessionLocal` 以保测试隔离；`main.py` 里路由模块须别名 `settings_api`（与 `settings = get_settings()` 撞名）。

## 验证流程

实现 → 后端测试 → `npm run build` → Playwright 截图核对 UI → commit + push。

- Playwright：登录页密码 `reanchor`；等待用 `page.wait_for_timeout(ms)`；抽屉内元素用 `page.locator('[data-slot="sheet-content"]')` 限定作用域。
- git push 走仓库级代理 `http://127.0.0.1:7897`；偶发 SSL 握手失败，重试即可。

## 路线图

- 一期已收尾：双指标 ENV 预警（FNG × 新闻情绪，样本量门槛 ≥10 条、|score|≥0.2 判极端，同向才报共振）
- 二期：AI Agent 交易助手（只读工具集起步）
