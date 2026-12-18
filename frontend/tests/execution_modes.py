"""验证回测模式提交、资金费单位及结果标注，所有 API 均为模拟数据。"""
import asyncio
import shutil
import subprocess
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from responsive_layout import ROOT, response_for


async def main():
    base = "http://127.0.0.1:4187"
    server = subprocess.Popen([shutil.which("node"), "node_modules/vite/bin/vite.js",
                               "--host", "127.0.0.1", "--port", "4187", "--strictPort"], cwd=ROOT)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=shutil.which("chromium"))
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            await page.add_init_script("localStorage.setItem('reanchor_token','test')")
            page.set_default_timeout(9000)
            sent = []

            async def mock(route):
                path = urlparse(route.request.url).path
                data = response_for(path)
                if path == "/api/v1/backtests" and route.request.method == "POST":
                    sent.append(route.request.post_data_json)
                    data = dict(job_id="job-1", status="running")
                elif path == "/api/v1/backtests/job-1":
                    data = dict(job_id="job-1", status="done")
                elif path.endswith("/result"):
                    data.update(allow_reversal=sent[-1]["allow_reversal"],
                                funding_per_8h=sent[-1]["funding_per_8h"])
                elif path.endswith("/trades"):
                    data["trades"][0].update(entry_fee=1, exit_fee=2, funding_cost=-.5)
                elif path.endswith("/equity"):
                    data["points"][0]["t"] = "2026-11-30T08:00:00"
                await route.fulfill(json=data)

            await page.route("**/api/**", mock)
            for _ in range(50):
                try:
                    await page.goto(base + "/backtest")
                    break
                except Exception:
                    await page.wait_for_timeout(200)
            submit = page.get_by_role("button", name="运行回测")
            await submit.click()
            await page.get_by_text("交易明细（1） · 只平仓", exact=False).wait_for()
            assert sent[0]["allow_reversal"] is False and sent[0]["funding_per_8h"] == 0
            await page.get_by_role("combobox", name="同信号反向开仓").click()
            await page.get_by_role("option", name="允许反手 · 研究").click()
            await page.get_by_label("资金费 bp / 8h").fill("-1.5")
            await submit.click()
            await page.get_by_text("研究反手 · -1.5 bp/8h", exact=False).wait_for()
            assert sent[1]["allow_reversal"] and sent[1]["funding_per_8h"] == -.00015
            for width in (1280, 390):
                await page.set_viewport_size({"width": width, "height": 900})
                await submit.scroll_into_view_if_needed()
                await page.wait_for_timeout(350)
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                await page.screenshot(path=ROOT / f"shot_execution_{width}.png")
            await browser.close()
    finally:
        server.terminate()
        server.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
