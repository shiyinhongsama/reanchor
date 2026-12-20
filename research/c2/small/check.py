import os

from playwright.sync_api import sync_playwright

from funding import ROOT

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL") or None)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto((ROOT / "ten-year.html").as_uri())
    for width in (1180, 390):
        page.set_viewport_size(dict(width=width, height=900))
        for i, count in enumerate([4, 15, 34]):
            page.locator("button").nth(i).click()
            page.select_option("#scenario", "fade50")
            assert "0 条" == page.locator("#hero b").last.inner_text()
            page.select_option("#scenario", "base")
            assert f"{count} 条" == page.locator("#hero b").last.inner_text()
            assert page.locator("#history tr").count() == 6
            assert page.locator("#results tr").count() == 14
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=ROOT / f"preview-{width}.png", full_page=True)
    assert not errors, errors
    browser.close()
