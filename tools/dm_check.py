import asyncio
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from playwright.async_api import async_playwright

ROOT = Path(ROOT)
COOKIE = ROOT / "_shared" / "secrets" / "douyin" / "cookies" / "default.json"
SHOT = ROOT / "state" / "check.png"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(
            storage_state=str(COOKIE),
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        await page.goto("https://www.douyin.com/chat?isPopup=1", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(8000)
        print("url", page.url, flush=True)
        print("items", await page.locator('[data-e2e="conversation-item"]').count(), flush=True)
        body = await page.evaluate("document.body.innerText")
        print("body", body[:600].replace("\n", " | "), flush=True)
        await page.screenshot(path=str(SHOT), full_page=False)
        await context.close()
        await browser.close()


asyncio.run(main())
