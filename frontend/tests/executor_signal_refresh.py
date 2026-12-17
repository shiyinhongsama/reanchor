"""执行器信号刷新回归：失败后不得保留旧结果，时间口径必须明确。"""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from responsive_layout import response_for

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:4174"


def signal_result():
    return {
        "executor_id": "ex-1", "symbol": "BTCUSDT", "timeframe": "4h",
        "as_of": "2026-12-01T00:00:00+00:00", "position": None,
        "entry_signal": 0, "exit_signal": False, "suggested_qty": 0,
        "suggested_stop": None, "close": 1359.85, "atr": 100.68,
        "slope": -94.1675, "dry_run": True, "note": "test",
        "explain": {"reason": "未入场"},
    }


async def main():
    node = os.environ.get("NODE_EXECUTABLE") or shutil.which("node.exe") or shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node")
    server = subprocess.Popen(
        [node, str(ROOT / "node_modules" / "vite" / "bin" / "vite.js"),
         "--host", "127.0.0.1", "--port", "4174", "--strictPort"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1280, "height": 800})
            await context.add_init_script("localStorage.setItem('reanchor_token', 'signal-test')")
            signal_calls = 0

            async def route_api(route):
                nonlocal signal_calls
                path = urlparse(route.request.url).path
                if path == "/api/v1/executors/ex-1/signal":
                    signal_calls += 1
                    if signal_calls != 2:
                        await route.fulfill(status=200, content_type="application/json",
                                            json=signal_result())
                    else:
                        await route.fulfill(status=502, content_type="application/json",
                                            json={"detail": "exchange offline"})
                    return
                await route.fulfill(status=200, content_type="application/json",
                                    json=response_for(path))

            await context.route("**/api/**", route_api)
            page = await context.new_page()
            for _ in range(50):
                try:
                    await page.goto(BASE, wait_until="domcontentloaded", timeout=1000)
                    break
                except Exception:
                    await asyncio.sleep(0.2)
            else:
                raise RuntimeError("Vite 测试服务未启动")

            await page.goto(f"{BASE}/executors", wait_until="networkidle")
            await page.locator('[data-desktop-table="executors"] tbody tr').first.click()
            sheet = page.locator('[data-slot="sheet-content"]')
            await sheet.wait_for(state="visible")
            refresh = sheet.get_by_role("button", name="计算当前信号")
            await refresh.click()
            await sheet.get_by_text("1,359.9", exact=True).wait_for(state="visible")

            await refresh.click()
            await sheet.get_by_text("本次刷新失败", exact=False).wait_for(state="visible")
            assert await sheet.get_by_text("1,359.9", exact=True).count() == 0, \
                "刷新失败后仍展示旧信号价格"
            assert signal_calls == 2
            await page.screenshot(path=str(ROOT.parents[1] / "executor-signal-error.png"), full_page=True)
            await refresh.click()
            await sheet.get_by_text("1,359.9", exact=True).wait_for(state="visible")
            await sheet.get_by_text("K 线开盘时间", exact=False).wait_for(state="visible")
            await page.screenshot(path=str(ROOT.parents[1] / "executor-signal-current.png"), full_page=True)
            print("executor signal refresh tests passed")
            await browser.close()
            return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
