import shutil

from playwright.sync_api import sync_playwright

from paths import output

with sync_playwright() as w:
    b = w.chromium.launch(
        executable_path=shutil.which("chromium"), args=["--no-sandbox"]
    )
    p = b.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    root = output
    p.goto((root / "report.html").as_uri())
    assert p.locator("#top tbody tr").count() == 24, errors
    for tf in ["4H", "12H", "1D"]:
        p.select_option("#tf", tf)
        for s in ["BTC", "ETH", "SOL", "Equal"]:
            p.select_option("#sym", s)
            for part in ["test", "train", "stress", "full"]:
                p.select_option("#part", part)
                assert p.locator("tr[data-n]").count() == 8
                assert p.locator("polyline").count() > 0
    p.locator('tr[data-n="Dual SMA"]').click()
    assert len(errors) == 0 and p.locator("polyline").count() == 2, errors
    p.locator("section").nth(1).screenshot(path=str(root / "preview.png"))
    for folder, filename in [
        ("blend", "portfolio.html"),
        ("squeeze", "report.html"),
        ("cycle", "cycle.html"),
        ("risk", "risk.html"),
    ]:
        file = root.parent / folder / filename
        p.goto(file.as_uri())
        assert p.locator("table").count() and not errors, errors
        if folder == "risk":
            p.select_option("#risk", "2")
            assert "27.95%" in p.locator("#res").inner_text()
        p.screenshot(path=str(file.parent / "preview.png"))
    b.close()
