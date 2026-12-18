"""用模拟 Gate 快照核对执行器止损告警与定仓详情，不连接实盘。"""
import asyncio
import shutil
import subprocess
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from responsive_layout import EXECUTOR, ROOT, response_for


async def main():
    base = "http://127.0.0.1:4186"
    server = subprocess.Popen([shutil.which("node"), "node_modules/vite/bin/vite.js",
                               "--host", "127.0.0.1", "--port", "4186", "--strictPort"], cwd=ROOT)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=shutil.which("chromium"))
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            await page.add_init_script("localStorage.setItem('reanchor_token','test')")
            status = "verified"
            kind = "position"

            async def mock(route):
                path = urlparse(route.request.url).path
                data = response_for(path)
                if path == "/api/v1/live/status":
                    data["enabled"] = True
                if path == "/api/v1/executors":
                    sizing = dict(account=395.83, fraction=.333, basis=131.81139, risk=.05, vt=1,
                                  distance=313.28, cap=3, price=1437.02, atr=104.42667, mult=3,
                                  suggested=.021037, qty=.021, fill=1449.42, notional=30.43782,
                                  contracts=2.1, quanto=.01)
                    position = dict(side=-1, qty=.021, current_stop=1750.3, sizing=sizing)
                    watch = dict(status=status, checked_at="2026-12-18T01:15:00Z")
                    if status == "verified":
                        watch.update(stop_kind=kind, managed=kind == "position", stop_id="1234567890123456789", trigger=1750.3, covered=2.1,
                                     contracts=2.1, mode="cross", leverage=200, leverage_warning=True,
                                     equity=395.83, allocated=131.81, margin=.17, value=30.44)
                    data = [dict(EXECUTOR, name="ETH 日线", symbol="ETHUSDT", timeframe="1d",
                                 equity_mode="account_pct", equity_pct=.333, equity_budget=1000,
                                 state=dict(position=position), protection=watch)]
                await route.fulfill(json=data)

            await page.route("**/api/**", mock)
            for _ in range(50):
                try:
                    await page.goto(base + "/executors")
                    break
                except Exception:
                    await page.wait_for_timeout(200)
            await page.locator('[data-desktop-table="executors"] tbody tr').first.click()
            sheet = page.locator('[data-slot="sheet-content"]')
            await sheet.get_by_text("已核实全量止损").wait_for()
            await sheet.get_by_text("原生持仓止损", exact=True).wait_for()
            await sheet.locator("summary").first.click()
            await sheet.get_by_text("风险预算", exact=False).wait_for()
            for width in (1280, 390):
                await page.set_viewport_size({"width": width, "height": 900})
                await page.wait_for_timeout(400)
                assert await sheet.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                await sheet.screenshot(path=ROOT / f"shot_watch_{width}.png")
            kind = "conditional"
            await sheet.get_by_text("独立条件单", exact=True).wait_for(timeout=10000)
            await sheet.get_by_text("重锚时不会自动撤销", exact=False).wait_for()
            await sheet.screenshot(path=ROOT / "shot_watch_legacy.png")
            status = "missing"
            await sheet.get_by_text("未找到匹配", exact=False).wait_for(timeout=10000)
            assert not await sheet.get_by_text("已核实全量止损").count()
            await browser.close()
    finally:
        server.terminate()
        server.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
