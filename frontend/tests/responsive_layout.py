"""移动端布局回归：真实 Chromium 视口 + 全量 API  mocks，不连接后端或交易所。"""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:4173"

NOW = "2026-12-01T08:00:00"
METRICS = {
    "symbol": "BTCUSDT", "total_return": 0.25, "annualized": 0.12,
    "sharpe": 1.2, "max_drawdown": -0.08, "calmar": 1.5,
    "trades": 3, "profit_factor": 1.4,
}
RUN = {
    "job_id": "job-1", "status": "done", "strategy": "ema_trend_v1",
    "symbols": ["BTCUSDT"], "timeframe": "4h", "params": {"k": 3},
    "risk_frac": 0.05, "vol_target": 0.25, "max_leverage": 3,
    "created_at": NOW, "metrics": METRICS,
}
EXECUTOR = {
    "id": "ex-1", "name": "BTC 趋势执行器", "strategy_name": "ema_trend_v1",
    "symbol": "BTCUSDT", "timeframe": "4h",
    "params": {"ema_n": 20, "slope_k": 5, "ma_type": "ema"},
    "equity_budget": 10000, "equity_mode": "fixed", "equity_pct": 1,
    "risk_frac": 0.05, "vol_target": 0.25, "max_leverage": 3,
    "status": "running",
    "state": {"position": None, "cash": 10000, "last_equity": 10250},
    "latest_signal": {"id": 1, "action": "hold", "bar_time": NOW},
    "created_at": NOW, "updated_at": NOW,
}
TICKER = {
    "symbol": "BTC", "last": 95000, "change_pct": 2.5,
    "volume_usd": 2_500_000_000, "high_24h": 97000, "low_24h": 91000,
}


def response_for(path):
    if path == "/api/health":
        return {}
    if path == "/api/v1/live/status":
        return {"enabled": False, "running_executors": 1, "open_positions": []}
    if path == "/api/v1/strategies":
        return {"strategies": [{
            "name": "ema_pullback_v1", "description": "回调入场",
            "params": {
                "ema_n": {"type": "int", "default": 15, "min": 5, "max": 200},
                "slope_k": {"type": "int", "default": 8, "min": 2, "max": 50},
            },
        }, {
            "name": "ema_trend_v1", "description": "趋势跟踪",
            "params": {"k": {"type": "float", "default": 3, "min": 1, "max": 5}},
        }]}
    if path == "/api/v1/executors":
        return [EXECUTOR]
    if path == "/api/v1/live/scheduler":
        return {"jobs": [{"executor_id": "ex-1", "next_run": NOW}]}
    if path == "/api/v1/market/env":
        return {"fng": None, "fng_state": None, "news": None, "news_state": None,
                "alert": False, "resonance": None}
    if path == "/api/v1/live/account":
        return {
            "configured": True, "sandbox": False, "as_of": NOW,
            "account": {"currency": "USDT", "equity": 10250, "wallet_balance": 10000,
                        "available": 9000, "unrealised_pnl": 250,
                        "position_margin": 1000, "order_margin": 0},
            "positions": [{
                "contract": "BTC_USDT", "side": "long", "size": 10,
                "entry_price": 90000, "mark_price": 95000, "unrealised_pnl": 250,
                "leverage": 2, "cross_leverage_limit": 0, "liq_price": 45000,
                "margin": 1000, "value": 2000,
            }],
        }
    if path == "/api/v1/market/overview":
        return {
            "as_of": NOW,
            "fng": {"value": 30, "label": "Fear", "prev_value": 28},
            "breadth": {"advancers": 60, "decliners": 35, "flat": 5,
                        "avg_change_pct": 1.2, "total_volume_usd": 50_000_000_000},
            "heatmap": [TICKER],
        }
    if path == "/api/v1/news/sentiment":
        return {"hours": 24, "score": 0.1, "count": 1, "bullish": 1, "bearish": 0, "neutral": 0}
    if path == "/api/v1/news":
        return {"news": [{"id": "n1", "source": "CoinDesk", "title": "Bitcoin market update",
                          "url": "", "lang": "en", "published_at": NOW,
                          "sentiment": "bullish", "score": 0.8}]}
    if path == "/api/v1/executors/ex-1/trades":
        return {
            "trades": [{
                "id": "trade-open", "executor_id": "ex-1", "symbol": "BTCUSDT",
                "side": -1, "qty": 0.02, "status": "open", "dry_run": True,
                "backfilled": True, "entry_time": NOW, "entry_bar_time": NOW,
                "entry_px": 100000, "entry_fee": 1.0, "entry_order_id": None,
                "exit_time": None, "exit_bar_time": None, "exit_px": None,
                "exit_fee": None, "exit_order_id": None, "close_reason": None,
                "gross_pnl": None, "net_pnl": None,
            }, {
                "id": "trade-closed", "executor_id": "ex-1", "symbol": "BTCUSDT",
                "side": 1, "qty": 0.01, "status": "closed", "dry_run": False,
                "backfilled": False, "entry_time": "2026-11-30T08:00:00",
                "entry_bar_time": "2026-11-30T08:00:00", "entry_px": 90000,
                "entry_fee": 0.45, "entry_order_id": "open-1",
                "exit_time": "2026-11-30T20:00:00", "exit_bar_time": "2026-11-30T20:00:00",
                "exit_px": 95000, "exit_fee": 0.45, "exit_order_id": "close-1",
                "close_reason": "signal_exit", "gross_pnl": 50.0, "net_pnl": 49.1,
            }],
            "stats": {
                "open_count": 1, "closed_count": 1, "win_count": 1, "loss_count": 0,
                "win_rate": 1.0, "profit_factor": None, "realized_pnl": 49.1,
                "total_fees": 0.9, "avg_pnl": 49.1, "avg_win": 49.1,
                "avg_loss": None, "avg_holding_hours": 12.0,
                "long_count": 1, "short_count": 0, "long_pnl": 49.1, "short_pnl": 0.0,
            },
        }
    if path == "/api/v1/executors/ex-1/signals":
        return {"signals": []}
    if path == "/api/v1/executors/ex-1/equity":
        return {"points": []}
    if path == "/api/v1/executors/ex-1/bars":
        return {"bars": [
            {"t": "2026-11-30T00:00:00", "o": 94_000, "h": 95_500, "l": 93_500, "c": 95_000,
             "ma": 94_500, "ma_offset": 94_200},
            {"t": "2026-11-30T04:00:00", "o": 95_000, "h": 96_000, "l": 94_700, "c": 95_500,
             "ma": 94_900, "ma_offset": 94_500},
            {"t": "2026-12-01T00:00:00", "o": 95_500, "h": 96_200, "l": 94_900, "c": 95_800,
             "ma": 95_300, "ma_offset": 94_900},
        ]}
    if path == "/api/v1/backtests":
        return [RUN]
    if path == "/api/v1/backtests/job-1/result":
        return {"job_id": "job-1", "per_symbol": [METRICS], "portfolio": METRICS}
    if path == "/api/v1/backtests/job-1/trades":
        return {"trades": [{
            "symbol": "BTCUSDT", "entry_time": NOW, "exit_time": NOW,
            "side": "long", "entry_px": 90000, "exit_px": 95000, "qty": 1,
            "reason": "signal_exit", "pnl": 250, "equity_after": 10250,
        }]}
    if path == "/api/v1/backtests/job-1/equity":
        return {"points": [{"t": NOW, "v": 10000}, {"t": NOW, "v": 10250}]}
    return {}


async def main():
    # 直接启动 Vite 的 Node 进程，确保测试结束不会遗留 npm 子进程。
    node = os.environ.get("NODE_EXECUTABLE") or shutil.which("node.exe") or shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node，请通过 NODE_EXECUTABLE 指定其绝对路径")
    server = subprocess.Popen(
        [node, str(ROOT / "node_modules" / "vite" / "bin" / "vite.js"),
         "--host", "127.0.0.1", "--port", "4173", "--strictPort"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 390, "height": 844})
            await context.add_init_script("localStorage.setItem('reanchor_token', 'layout-test')")

            async def route_api(route):
                await route.fulfill(status=200, content_type="application/json",
                                    json=response_for(urlparse(route.request.url).path))

            await context.route("**/api/**", route_api)
            for _ in range(50):
                try:
                    probe = await context.new_page()
                    await probe.goto(BASE, wait_until="domcontentloaded", timeout=1000)
                    await probe.close()
                    break
                except Exception:
                    await asyncio.sleep(0.2)
            else:
                raise RuntimeError("Vite 测试服务未启动")

            failures = []

            async def check(name, path, mobile_key, texts):
                page = await context.new_page()
                try:
                    await page.goto(f"{BASE}{path}", wait_until="networkidle")
                    overflow = await page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                    assert not overflow, "页面出现整体横向溢出"
                    nav = page.locator('[data-mobile-nav="true"]')
                    assert await nav.count() == 1 and await nav.is_visible(), "缺少可见的移动端导航"
                    assert await nav.get_by_role("link").count() == 5, "移动端导航入口不完整"
                    mobile = page.locator(f'[data-mobile-list="{mobile_key}"]')
                    assert await mobile.count() == 1 and await mobile.is_visible(), "缺少移动端完整信息列表"
                    for text in texts:
                        assert await mobile.get_by_text(text, exact=False).count() > 0, f"手机端看不到：{text}"
                    await page.screenshot(path=str(ROOT / "tests" / f"responsive-{name}-mobile.png"), full_page=True)
                except Exception as exc:
                    failures.append(f"{name}: {exc}")
                    await page.screenshot(path=str(ROOT / "tests" / f"responsive-{name}-failed.png"), full_page=True)
                finally:
                    await page.close()

            cases = [
                ("market", "/market", "market", ["24h 区间位置", "95,000"]),
                ("executors", "/executors", "executors", ["账面权益", "下次触发", "暂停"]),
                ("account", "/account", "account", ["强平价格", "保证金", "45,000"]),
                ("compare", "/compare", "compare", ["参数", "k=3", "夏普"]),
                ("backtest", "/backtest?job=job-1", "backtest", ["事后权益", "10,250", "信号出场"]),
            ]
            for case in cases:
                await check(*case)

            # 窄屏与关键弹窗：所有操作入口必须在视口内，不发起任何真实请求。
            for name, path, mobile_key, _ in cases:
                page = await context.new_page()
                await page.set_viewport_size({"width": 320, "height": 740})
                try:
                    await page.goto(f"{BASE}{path}", wait_until="networkidle")
                    assert not await page.evaluate("document.documentElement.scrollWidth > window.innerWidth"), "320px 出现横向溢出"
                    assert await page.locator(f'[data-mobile-list="{mobile_key}"]').is_visible(), "320px 信息列表不可见"
                except Exception as exc:
                    failures.append(f"{name}@320: {exc}")
                finally:
                    await page.close()

            page = await context.new_page()
            page.on("pageerror", lambda exc: print(f"page error: {exc}"))
            try:
                await page.goto(f"{BASE}/executors", wait_until="networkidle")
                await page.get_by_role("button", name="新建执行器").click()
                dialog = page.locator('[data-slot="dialog-content"]')
                await page.wait_for_timeout(300)
                box = await dialog.bounding_box()
                assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390, f"新建执行器弹窗超出手机视口：{box}"
                input_values = await dialog.locator("input").evaluate_all("(els) => els.map((e) => e.value)")
                for default in ("15", "8", "1.25"):
                    assert default in input_values, f"新建执行器缺少默认值 {default}：{input_values}"
                await page.keyboard.press("Escape")
                await dialog.wait_for(state="hidden")
                await page.locator('[data-mobile-list="executors"] [data-mobile-item] button').first.click()
                await page.screenshot(path=str(ROOT / "tests" / "responsive-executor-after-click.png"), full_page=True)
                sheet = page.locator('[data-slot="sheet-content"]')
                await sheet.wait_for(state="visible")
                await page.wait_for_timeout(500)
                assert await sheet.get_by_text("EMA20", exact=True).is_visible(), "缺少当前均线图例"
                assert await sheet.get_by_text("EMA20 · 5 根前", exact=True).is_visible(), "缺少偏移均线图例"
                assert await sheet.get_by_role("tab", name="交易记录 · 2").is_visible(), "缺少交易记录标签"
                assert await sheet.get_by_text("+49.10U", exact=True).first.is_visible(), "看不到已平仓净盈亏"
                await sheet.locator('button[aria-expanded]').filter(has_text="已平仓").first.click()
                assert await sheet.get_by_text("close-1", exact=True).is_visible(), "展开交易后看不到平仓订单号"
                await page.screenshot(path=str(ROOT / "tests" / "responsive-executor-trades-mobile.png"), full_page=True)
                await sheet.get_by_role("tab", name="绩效统计").click()
                assert await sheet.get_by_text("已实现净利润", exact=True).is_visible(), "缺少绩效统计"
                assert await sheet.get_by_text("100.0%", exact=True).is_visible(), "缺少胜率统计"
                box = await sheet.bounding_box()
                assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390, f"执行器详情抽屉超出手机视口：{box}"
                assert not await page.evaluate("document.documentElement.scrollWidth > window.innerWidth"), "交易标签页导致整体横向溢出"
                await page.screenshot(path=str(ROOT / "tests" / "responsive-executor-sheet-mobile.png"), full_page=True)
            except Exception as exc:
                failures.append(f"dialogs: {exc}")
            finally:
                await page.close()

            page = await context.new_page()
            await page.set_viewport_size({"width": 1280, "height": 800})
            await page.route("**/api/v1/backtests?*", lambda route: route.fulfill(
                status=200, content_type="application/json", json=[]))
            await page.goto(f"{BASE}/compare", wait_until="networkidle")
            try:
                empty = page.locator('[data-desktop-table="compare"]').get_by_text("暂无回测存档")
                assert await empty.is_visible(), "桌面对比页丢失空存档提示"
            except Exception as exc:
                failures.append(f"desktop-empty: {exc}")
            await page.close()

            page = await context.new_page()
            await page.set_viewport_size({"width": 1280, "height": 800})
            await page.goto(f"{BASE}/executors", wait_until="networkidle")
            try:
                assert await page.locator('[data-desktop-table="executors"]').is_visible(), "桌面表格被意外隐藏"
                assert not await page.locator('[data-mobile-list="executors"]').is_visible(), "桌面端重复显示手机卡片"
                await page.locator('[data-desktop-table="executors"] tbody tr').first.click()
                desktop_sheet = page.locator('[data-slot="sheet-content"]')
                await desktop_sheet.wait_for(state="visible")
                await page.wait_for_timeout(500)
                assert await desktop_sheet.get_by_text("EMA20", exact=True).is_visible()
                assert await desktop_sheet.get_by_text("EMA20 · 5 根前", exact=True).is_visible()
                assert await desktop_sheet.get_by_role("tab", name="交易记录 · 2").is_visible()
                assert await desktop_sheet.get_by_role("tab", name="绩效统计").is_visible()
                assert await desktop_sheet.get_by_text("+49.10U", exact=True).first.is_visible()
                await page.screenshot(path=str(ROOT / "tests" / "responsive-executor-sheet-desktop.png"), full_page=True)
            except Exception as exc:
                failures.append(f"desktop: {exc}")
            await page.close()
            await browser.close()

            if failures:
                print("\n".join(failures))
                return 1
            print("responsive layout tests passed: 5 mobile pages + desktop table")
            return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
