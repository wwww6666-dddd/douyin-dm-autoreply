#!/usr/bin/env python
"""查看账号里的表情/表情包，并生成可读的编号图。

不会发送消息；只打开私信会话、点开表情面板、读取缩略图。
用法：
  dm_stickers.py --title "<对象昵称>" --mode sticker --download --sheet
  dm_stickers.py --title "<对象昵称>" --mode emoji
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from playwright.async_api import async_playwright

from dm_autoreply import CHAT_URL, COOKIE, open_conversation, wait_ready

ROOT = Path(ROOT)
STATE = ROOT / "_shared" / "state" / "douyin-dm"
TMP = ROOT / "_cache" / "tmp" / "stickers"


def slug(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", text).strip("-")[:30] or "chat"


async def read_items(page, mode: str) -> list[dict]:
    if mode == "emoji":
        return await page.evaluate(
            """() => Array.from(document.querySelectorAll('.componentsemojitabPanel .emojiEmojiItememojiItem')).map((el, i) => {
                const desc = el.querySelector('.emojiEmojiItememojiItemDesc');
                const img = el.querySelector('img');
                return {index: i, name: desc ? desc.innerText.trim() : '', url: img ? img.src : ''};
            })"""
        )
    return await page.evaluate(
        """() => Array.from(document.querySelectorAll('.componentsemojitabPanel .emojiEmojiItemimgBox')).map((el, i) => {
            const fk = Object.keys(el).find(k => k.startsWith('__reactFiber$'));
            let f = fk ? el[fk] : null;
            let sticker = null;
            for (let j = 0; f && j < 40; j++, f = f.return) {
                if (f.memoizedProps && f.memoizedProps.sticker) { sticker = f.memoizedProps.sticker; break; }
            }
            const raw = sticker || {};
            const s = raw && raw.sticker ? raw.sticker : raw;
            const pickUrl = (v) => {
                if (!v) return '';
                if (typeof v === 'string') return v;
                if (Array.isArray(v.url_list)) return v.url_list[0] || '';
                if (typeof v.url === 'string') return v.url;
                return '';
            };
            return {
                index: i,
                name: (raw && raw.desc) || (s && s.display_name) || '',
                url: (raw && raw.firstPath) || pickUrl(s && s.static_url) || pickUrl(s && s.animate_url) || '',
                width: (raw && raw.width) || (s && s.width) || 0,
                height: (raw && raw.height) || (s && s.height) || 0
            };
        })"""
    )


def ext_from(content_type: str, url: str) -> str:
    if "webp" in content_type:
        return ".webp"
    if "gif" in content_type:
        return ".gif"
    if "jpeg" in content_type or "jpg" in content_type:
        return ".jpg"
    if ".webp" in url:
        return ".webp"
    if ".gif" in url:
        return ".gif"
    return ".png"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", required=True)
    parser.add_argument("--mode", choices=["sticker", "emoji"], default="sticker")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--sheet", action="store_true")
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            ignore_https_errors=True,
            storage_state=str(COOKIE),
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = await context.new_page()
        await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
        if not await wait_ready(page):
            print(json.dumps({"ok": False, "error": "chat_not_ready"}, ensure_ascii=False))
            await browser.close()
            return
        if not await open_conversation(page, args.title):
            print(json.dumps({"ok": False, "error": "open_failed", "title": args.title}, ensure_ascii=False))
            await browser.close()
            return
        await page.locator("svg.messageMsgInputiconAction").first.click(force=True)
        await asyncio.sleep(1)

        if args.mode == "sticker":
            tabs = page.locator(".emojiEmojisModalTabsubTab")
            enabled = []
            for i in range(await tabs.count()):
                cls = await tabs.nth(i).get_attribute("class") or ""
                if "disabled" not in cls:
                    enabled.append(i)
            if len(enabled) < 4:
                print(json.dumps({"ok": False, "error": "sticker_tab_not_found"}, ensure_ascii=False))
                await browser.close()
                return
            await tabs.nth(enabled[3]).click(force=True)
            await asyncio.sleep(1.2)

        items = await read_items(page, args.mode)
        items = items[: args.limit]
        for item in items:
            item.pop("width", None) if args.mode == "sticker" else None
            item.pop("height", None) if args.mode == "sticker" else None

        out_dir = TMP / f"{slug(args.title)}-{args.mode}"
        out_dir.mkdir(parents=True, exist_ok=True)
        sheet = ""
        if args.download and args.mode == "sticker":
            files = []
            for item in items:
                url = item.get("url") or ""
                if not url:
                    continue
                try:
                    resp = await context.request.get(url, timeout=20000)
                    if not resp.ok:
                        continue
                    body = await resp.body()
                    name = item.get("name") or f"sticker-{item['index']:02d}"
                    safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_", name)[:20] or f"sticker-{item['index']:02d}"
                    path = out_dir / f"{item['index']:02d}-{safe}{ext_from(resp.headers.get('content-type', ''), url)}"
                    path.write_bytes(body)
                    item["path"] = str(path)
                    files.append(str(path))
                except Exception as e:
                    item["download_error"] = repr(e)[:120]
            if args.sheet and files:
                sheet = str(out_dir / "sheet.jpg")
                try:
                    thumbs = []
                    thumb_dir = out_dir / "thumbs"
                    thumb_dir.mkdir(exist_ok=True)
                    for i, f in enumerate(files):
                        thumb = thumb_dir / f"{i:02d}.png"
                        subprocess.run(
                            ["convert", f"{f}[0]", "-resize", "120x120", str(thumb)],
                            check=True,
                            capture_output=True,
                            timeout=20,
                        )
                        thumbs.append(str(thumb))
                    subprocess.run(
                        ["montage", "-label", "%f", *thumbs, "-tile", "5x10", "-geometry", "120x120+6+6", sheet],
                        check=True,
                        capture_output=True,
                        timeout=60,
                    )
                except Exception:
                    sheet = ""

        print(
            json.dumps(
                {
                    "ok": True,
                    "title": args.title,
                    "mode": args.mode,
                    "count": len(items),
                    "items": items,
                    "dir": str(out_dir),
                    "sheet": sheet,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
