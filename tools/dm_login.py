#!/usr/bin/env python3
"""云主机抖音扫码登录：headless 打开聊天页，循环把登录二维码截到 state/login.png。"""
import asyncio
import json
import time
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "_cache" / "douyin-dm-profile"
SHOT = ROOT / "state" / "login.png"
STATUS = ROOT / "state" / "login-status.json"
COOKIE = ROOT / "_shared" / "secrets" / "douyin" / "cookies" / "default.json"
CHAT_URL = "https://www.douyin.com/chat?isPopup=1"


def save_status(**kw):
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(kw, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS)


async def chat_ready(page) -> bool:
    """只有会话列表真的出现才算登录成功；只看 Cookie 会把过期会话误判为已登录。"""
    try:
        return await page.locator('[data-e2e="conversation-item"]').count() > 0
    except Exception:
        return False


async def main():
    PROFILE.mkdir(parents=True, exist_ok=True)
    SHOT.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(PROFILE),
            headless=True,
            ignore_https_errors=True,
            viewport={"width": 1280, "height": 900},
            locale="zh-CN",
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--ignore-certificate-errors", "--allow-running-insecure-content"],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(6000)

        # 尽量切到扫码 tab，保证截图里是二维码而不是验证码表单
        for sel in ['text=扫码登录', 'button:has-text("扫码登录")']:
            try:
                el = page.locator(sel).first
                if await el.count():
                    await el.click(timeout=3000)
                    break
            except Exception:
                pass
        await page.wait_for_timeout(2500)

        deadline = time.time() + 600
        i = 0
        while time.time() < deadline:
            if await chat_ready(page):
                state = await ctx.storage_state()
                COOKIE.parent.mkdir(parents=True, exist_ok=True)
                tmp_cookie = COOKIE.with_suffix(".tmp")
                tmp_cookie.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                tmp_cookie.replace(COOKIE)
                save_status(ok=True, ts=time.time(), msg="logged_in")
                print("LOGGED_IN", flush=True)
                await ctx.close()
                return
            tmp = SHOT.with_suffix(".tmp.png")
            await page.screenshot(path=str(tmp), full_page=False)
            tmp.replace(SHOT)
            save_status(ok=False, ts=time.time(), msg="waiting_scan")
            i += 1
            if i % 6 == 0:
                try:
                    await page.reload(wait_until="domcontentloaded", timeout=30000)
                    await page.wait_for_timeout(4500)
                except Exception:
                    pass
            await page.wait_for_timeout(5000)

        save_status(ok=False, ts=time.time(), msg="timeout")
        print("TIMEOUT", flush=True)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
