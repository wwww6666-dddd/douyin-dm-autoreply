#!/usr/bin/env python
"""看私信里的分享视频：走网页版「AI抖音」面板取视频总结 + 评论区解读。

做法（全程 DOM 选择器，不截图、不点坐标）：
  1. 用 itemId 打开 https://www.douyin.com/jingxuan?modal_id=<id>
  2. 关掉「我知道了」引导层，点右侧 rail 的 div.ai-douyin-entry
  3. 等 div.douyin-chat-editor 出现，读面板正文（总结）
  4. 往 contenteditable 里输入「评论区在说什么」回车，取新增回答
  拿不到面板时退回播放器底部「章节要点」，再退回截图。

用法：
  dm_video.py --title "<对象昵称>"                  # 打开会话里最后一条视频卡片
  dm_video.py --title "<对象昵称>" --index 2        # 倒数第 2 条视频
  dm_video.py --url "https://www.douyin.com/video/xxx"
  dm_video.py --url "..." --ask "评论区在说什么"
  dm_video.py --title "<对象昵称>" --dump           # 落盘整页/各 iframe 文本，排查用

输出 JSON：
  {"ok": true, "source": "ai_douyin", "ai_panel": ["..."], "ai_comments": "...",
   "chapter": ["..."], "video_src": "...", "screenshot": "...", "note": "..."}

只读：不发送、不点赞、不评论。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from playwright.async_api import async_playwright

from dm_autoreply import CHAT_URL, COOKIE, open_conversation, wait_ready

ROOT = Path(ROOT)
TMP = ROOT / "_cache" / "tmp"

AI_RE = re.compile(r"AI\s*(解析|总结|摘要|速看|帮你总结)", re.I)
STOP_LINES = ("展开", "收起", "查看更多", "查看全部", "回复", "分享", "收藏", "举报", "不感兴趣", "相关推荐")
MODAL_URL = "https://www.douyin.com/jingxuan?modal_id={id}"
ITEM_RE = re.compile(r"(?:video|note)/(\d{15,20})|modal_id=(\d{15,20})")
AI_TABS = {"TA的作品", "评论", "合集", "相关推荐", "详情", "AI抖音"}
AI_FOOTER = "以上内容由AI生成，仅供参考"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def pick_chapters(text: str) -> list[str]:
    """网页版 AI 总结在播放器底部「章节要点」里：一段总述 + 分章节。"""
    lines = [x.strip() for x in (text or "").splitlines()]
    for i, line in enumerate(lines):
        if line != "章节要点":
            continue
        block: list[str] = []
        for nxt in lines[i + 1 : i + 32]:
            t = nxt.strip()
            if not t:
                if block:
                    break
                continue
            if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", t):
                continue
            if t in ("展开", "收起", "选集", "下一章", "发送", "倍速", "智能", "清屏", "连播"):
                break
            if "#" in t or "发布时间" in t:
                block = []
                break
            block.append(_clean(t))
            if len("".join(block)) > 700:
                break
        joined = "".join(block)
        if len(joined) > 40 and re.search(r"[\u4e00-\u9fff]{8}", joined):
            return block[:8]
    return []


def pick_summary(text: str) -> list[str]:
    """从页面文本里抠出 AI 解析那段，尽量短。"""
    lines = [x.strip() for x in (text or "").splitlines()]
    for i, line in enumerate(lines):
        if not AI_RE.search(line.replace(" ", "")):
            continue
        body = re.split(r"[：:]", line, maxsplit=1)
        if len(body) == 2 and len(_clean(body[1])) >= 6:
            return [_clean(body[1])]
        out: list[str] = []
        for nxt in lines[i + 1 : i + 12]:
            t = nxt.strip()
            if not t:
                if out:
                    break
                continue
            if any(t.startswith(s) for s in STOP_LINES):
                break
            if len(t) <= 2:
                continue
            out.append(_clean(t))
            if len("".join(out)) > 400:
                break
        if out:
            return out[:6]
    return []


PANEL_JS = "() => !!document.querySelector('.douyin-chat-editor')"
ENTRY_JS = "() => document.querySelectorAll('.ai-douyin-entry').length"
GUIDE_JS = """() => {
  const el = [...document.querySelectorAll('*')].find(e => e.children.length === 0 && (e.textContent || '').trim() === '我知道了');
  if (!el) return false;
  (el.closest('button') || el.parentElement || el).click();
  return true;
}"""
PANEL_TEXT_JS = """() => {
  const e = document.querySelector('.douyin-chat-editor');
  if (!e) return '';
  let n = e;
  for (let i = 0; i < 7 && n; i++) n = n.parentElement;
  return n ? (n.innerText || '') : '';
}"""


async def _dismiss_guide(page) -> None:
    for _ in range(4):
        hit = await page.evaluate(GUIDE_JS)
        if not hit:
            return
        await asyncio.sleep(1.2)


async def _wait_entry(page, sec: int = 40) -> bool:
    for _ in range(max(1, sec // 2)):
        if await page.evaluate(ENTRY_JS):
            return True
        await asyncio.sleep(2)
    return False


def clean_panel(text: str) -> list[str]:
    """把 AI抖音 面板整段文字切成正文行，去掉页签和尾巴建议。"""
    out: list[str] = []
    for raw in (text or "").splitlines():
        t = raw.strip()
        if not t or t in AI_TABS or t == AI_FOOTER:
            continue
        if t.startswith("内容主线") or t.startswith("视频总结"):
            continue
        if re.fullmatch(r"\d{1,2}:\d{2}", t):
            continue
        out.append(t)
    return out


async def panel_text(page) -> str:
    try:
        return await page.evaluate(PANEL_TEXT_JS)
    except Exception:
        return ""


async def open_ai_panel(page, tries: int = 3) -> bool:
    """DOM 直点右侧 rail 的 AI抖音 入口（不靠坐标、不靠截图）。"""
    if not await _wait_entry(page):
        return False
    await _dismiss_guide(page)
    for _ in range(tries):
        try:
            await page.evaluate("() => document.querySelectorAll('.ai-douyin-entry')[0].click()")
        except Exception:
            pass
        for _ in range(15):
            await asyncio.sleep(2)
            if await page.evaluate(PANEL_JS):
                return True
    return False


async def ask_ai(page, question: str) -> str:
    """在面板输入框里提问，返回新增的回答文本。"""
    if not question:
        return ""
    try:
        editor = page.locator(".douyin-chat-editor").first
        await editor.click(timeout=5000)
        await page.keyboard.type(question)
        await page.keyboard.press("Enter")
    except Exception:
        return ""
    base = await panel_text(page)
    last = base
    for _ in range(14):
        await asyncio.sleep(3)
        last = await panel_text(page)
        if last and "正在" not in last and len(last) > len(base) + 20:
            break
    if not last or last == base:
        return ""
    tail = ""
    if question and question in last:
        tail = last[last.rfind(question) + len(question):]
    elif last.startswith(base):
        tail = last[len(base):]
    lines = clean_panel(tail)
    while lines and len(lines[-1]) <= 30 and lines[-1].endswith(("？", "?")):
        lines.pop()
    return "\n".join(lines)


async def ai_brief(page, item_id: str, question: str = "评论区在说什么") -> dict:
    """打开 jingxuan?modal_id 沉浸页，用 AI抖音 面板取总结 + 评论区解读。"""
    if not item_id:
        return {}
    try:
        await page.goto(MODAL_URL.format(id=item_id), wait_until="domcontentloaded", timeout=60000)
    except Exception:
        return {}
    await asyncio.sleep(6)
    if not await open_ai_panel(page):
        return {}
    text = ""
    for _ in range(15):
        await asyncio.sleep(3)
        text = await panel_text(page)
        if text and "正在" not in text and len(text) > 80:
            break
    summary = clean_panel(text)
    fact = await ask_ai(page, "这个视频里实际拍了什么？只描述画面，不要猜。")
    answer = await ask_ai(page, question)
    if not summary and not answer and not fact:
        return {}
    return {"summary": summary, "fact": fact, "comments": answer, "raw": text, "item_id": item_id}


async def scan(page, before: dict | None = None) -> dict:
    """主页面 + 所有 iframe 一起找 AI 解析，顺便拿视频地址和描述。

    before 是点开视频前的 {frame_url: text}；只在新出现的文字里找 AI 解析，
    免得把聊天里“ai解析”这类旧消息误当成总结。
    """
    texts = []
    frames = []
    for f in page.frames:
        try:
            t = await f.evaluate("() => document.body ? (document.body.innerText || '') : ''")
        except Exception:
            continue
        if not t or not t.strip():
            continue
        old_lines = set()
        if before and f.url in before:
            old_lines = {x.strip() for x in before[f.url].splitlines() if x.strip()}
        new_lines = [x for x in t.splitlines() if x.strip() and x.strip() not in old_lines]
        frames.append({"url": f.url[:120], "text": t, "new": "\n".join(new_lines)})
        if new_lines:
            texts.append("\n".join(new_lines))
    ai: list[str] = []
    for t in texts:
        ai = pick_summary(t)
        if ai:
            break
    src = ""
    try:
        src = await page.evaluate(
            """() => {
                const v = document.querySelector('video');
                return v ? (v.currentSrc || v.src || '') : '';
            }"""
        )
    except Exception:
        pass
    comments = []
    try:
        comments = await page.evaluate(
            """() => Array.from(document.querySelectorAll('[data-e2e="comment-item"], .comment-item'))
                .slice(0, 6).map(x => (x.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 80)).filter(Boolean)"""
        )
    except Exception:
        comments = []
    chapter = []
    for t in texts:
        chapter = pick_chapters(t)
        if chapter:
            break
    return {"ai_summary": ai, "chapter": chapter, "frames": frames, "video_src": src, "comments": comments}


SHARE_CARD_JS = r"""() => {
  const pick = (n) => {
    const fk = Object.keys(n).find(k => k.startsWith('__reactFiber'));
    if (!fk) return null;
    let f = n[fk], depth = 0;
    while (f && depth < 25) {
      const mp = f.memoizedProps || {};
      const candidates = [mp.message, mp.virtualItem, mp.parsedContent];
      for (const c of candidates) {
        if (c && c.parsedContent && c.parsedContent.itemId) return c.parsedContent;
        if (c && c.itemId && (c.content_title !== undefined || c.content_name !== undefined || c.awemeType !== undefined)) return c;
      }
      f = f.return; depth++;
    }
    return null;
  };
  const out = [];
  for (const el of document.querySelectorAll('[data-message-server-id]')) {
    const card = el.querySelector('.MessageItemShareAwemecontainer') || el.querySelector('.MessageItemShareAwemeContainer') || el.querySelector('[class*="MessageItemShareAweme"]');
    if (!card) continue;
    const r = card.getBoundingClientRect();
    const text = (card.innerText || '').trim().slice(0, 60);
    let itemId = '', title = '', aweType = null, imageCount = 0, source = '';
    const a = card.querySelector('a[href*="/video/"], a[href*="modal_id="], a[href*="/note/"]');
    if (a) {
      const m = a.href.match(/(?:video|note)\/(\d{15,20})|modal_id=(\d{15,20})/);
      if (m) { itemId = m[1] || m[2]; source = 'href'; }
    }
    if (!itemId) {
      for (const n of [el, card, ...card.querySelectorAll('*')]) {
        for (const at of n.attributes || []) {
          if (at.name === 'data-message-server-id') continue;
          const m = (at.value || '').match(/^\d{15,20}$/);
          if (m) { itemId = m[0]; source = 'attr:' + at.name; break; }
        }
        if (itemId) break;
      }
    }
    if (!itemId) {
      const pc = pick(el) || pick(card);
      if (pc) {
        itemId = String(pc.itemId || '');
        title = pc.content_title || pc.content_name || '';
        aweType = pc.awemeType;
        imageCount = pc.image_count || 0;
        source = 'fiber';
      }
    }
    out.push({id: el.getAttribute('data-message-server-id'), itemId, title, aweType, imageCount,
              text, source, x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
  }
  return out;
}"""


async def collect_share_cards(page) -> list[dict]:
    try:
        cards = await page.evaluate(SHARE_CARD_JS)
    except Exception:
        return []
    return cards or []


async def snapshot(page) -> dict:
    out = {}
    for f in page.frames:
        try:
            t = await f.evaluate("() => document.body ? (document.body.innerText || '') : ''")
        except Exception:
            continue
        if t:
            out[f.url] = t
    return out


def _ocr_top(png: Path) -> list[str]:
    """识别视频截图顶部字幕/弹幕，给“狗/雕塑”这类误判留一个人工证据。"""
    if not shutil.which("tesseract"):
        return []
    crop = TMP / "video-top.png"
    try:
        if shutil.which("convert"):
            subprocess.run(
                ["convert", str(png), "-crop", "1440x360+0+0", "+repage", "-resize", "200%", str(crop)],
                check=False, timeout=12,
            )
            src = crop if crop.exists() else png
        else:
            src = png
        out = subprocess.run(
            ["tesseract", str(src), "stdout", "-l", "chi_sim"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:
        return []
    lines = []
    for raw in out.splitlines():
        t = re.sub(r"\s+", " ", raw).strip()
        if len(t) >= 3 and re.search(r"[\u4e00-\u9fff]", t):
            lines.append(t[:80])
    return lines[:8]


async def run(title: str, url: str, index: int, dump: bool, ask: str = "评论区在说什么") -> dict:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required",
                "--mute-audio",
                "--ignore-certificate-errors",
                "--allow-running-insecure-content",
            ],
        )
        context = await browser.new_context(
            ignore_https_errors=True,
            storage_state=str(COOKIE),
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = await context.new_page()
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url))
        try:
            before = None
            target: dict = {}
            item_id = ""
            if url:
                opened = True
                m = ITEM_RE.search(url or "")
                item_id = next((g for g in (m.groups() if m else ()) if g), "")
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            else:
                await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
                if not await wait_ready(page):
                    return {"ok": False, "error": "chat_not_ready"}
                if not await open_conversation(page, title):
                    return {"ok": False, "error": "open_failed", "title": title}
                await asyncio.sleep(1.5)
                bullets = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('[data-message-server-id]'))
                        .filter(el => el.querySelector('.BulletBulletVideocontainer'))
                        .map(el => {
                            const card = el.querySelector('.BulletBulletVideocontainer');
                            const r = card.getBoundingClientRect();
                            return {id: el.getAttribute('data-message-server-id'),
                                    x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
                                    text: (card.innerText || '').trim().slice(0, 60)};
                        })"""
                )
                if not bullets:
                    return {"ok": False, "error": "no_video_in_conversation", "title": title}
                target = bullets[-index] if index <= len(bullets) else bullets[-1]
                for _ in range(3):
                    await page.evaluate(
                        """(mid) => {
                            const el = document.querySelector('[data-message-server-id="' + mid + '"]');
                            if (!el) return;
                            const card = el.querySelector('.BulletBulletVideocontainer');
                            if (!card) return;
                            let p = el.parentElement;
                            while (p) {
                                const st = getComputedStyle(p);
                                if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && p.scrollHeight > p.clientHeight + 4) break;
                                p = p.parentElement;
                            }
                            if (p) {
                                const pr = p.getBoundingClientRect();
                                const cr = card.getBoundingClientRect();
                                p.scrollTop += (cr.top + cr.height / 2) - (pr.top + pr.height / 2);
                            }
                            card.scrollIntoView({ block: 'center', behavior: 'instant' });
                        }""",
                        target["id"],
                    )
                    await asyncio.sleep(1.2)
                    probe = await page.evaluate(
                        """(mid) => {
                            const el = document.querySelector('[data-message-server-id="' + mid + '"]');
                            const card = el && el.querySelector('.BulletBulletVideocontainer');
                            if (!card) return null;
                            const r = card.getBoundingClientRect();
                            return { y: Math.round(r.y + r.height / 2) };
                        }""",
                        target["id"],
                    )
                    if probe and 40 <= probe["y"] <= 860:
                        break
                rects = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('[data-message-server-id]'))
                        .filter(el => el.querySelector('.BulletBulletVideocontainer'))
                        .map(el => {
                            const card = el.querySelector('.BulletBulletVideocontainer');
                            const r = card.getBoundingClientRect();
                            return {id: el.getAttribute('data-message-server-id'),
                                    x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
                        })"""
                )
                hit = next((x for x in rects if x["id"] == target["id"]), None) or (rects[-1] if rects else None)
                if not hit or hit["y"] < 30 or hit["y"] > 870:
                    return {"ok": False, "error": "video_not_visible", "title": title, "found": len(bullets), "y": hit["y"] if hit else None}
                before = await snapshot(page)
                await page.mouse.click(hit["x"], hit["y"])
                await asyncio.sleep(6)
                opened = True
                # 点开后从详情接口里捞 aweme id，再用 modal 页开 AI抖音
                for u in reversed(reqs):
                    mm = re.search(r"(?:aweme_id|item_ids|item_id|group_id)=(\d{15,20})", u)
                    if mm:
                        item_id = mm.group(1)
                        break

            ai = {}
            if item_id:
                ai_page = await context.new_page()
                ai = await ai_brief(ai_page, item_id, ask)
                if not ai:
                    await ai_page.close()

           # 「章节要点」的文本在关闭状态也能读到，别去点，点了反而会收起

            result = await scan(page, before)
            for _ in range(3):
                if result["ai_summary"] or result["chapter"]:
                    break
                await asyncio.sleep(2)
                result = await scan(page, before)

            png = TMP / "video-shot.png"
            TMP.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(png))
            ocr = _ocr_top(png)

            desc = ""
            new_text = result["frames"][0]["new"] if result["frames"] else ""
            for line in (new_text or "").splitlines():
                t = line.strip()
                if len(t) > 18 and "#" in t:
                    desc = t[:200]
                    break

            out = {
                "ok": True,
                "opened": opened,
                "source": "ai_douyin" if ai else ("chapter" if result["chapter"] else "page"),
                "ai_panel": ai.get("summary", []),
                "ai_fact": ai.get("fact", ""),
                "ai_comments": ai.get("comments", ""),
                "ai_summary": result["ai_summary"],
                "chapter": result["chapter"],
                "desc": desc,
                "video_src": result["video_src"],
                "comments": result["comments"],
                "ocr": ocr,
                "screenshot": str(png),
                "video": target,
                "item_id": item_id,
            }
            if not ai and not result["ai_summary"] and not result["chapter"]:
                out["note"] = "AI抖音 面板没打开，页面也没有章节要点；先看 screenshot，再用 video_src 抽帧。"
            if dump:
                TMP.mkdir(parents=True, exist_ok=True)
                dump_path = TMP / "video-dump.txt"
                dump_path.write_text(
                    "\n".join(f"### {f['url']}\n{f['text']}" for f in result["frames"]),
                    encoding="utf-8",
                )
                out["dump"] = str(dump_path)
            return out
        finally:
            try:
                await context.close()
            except Exception:
                pass
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default="", help="会话标题；不传 --url 时必须给")
    parser.add_argument("--url", default="", help="视频页链接，给了就直接开")
    parser.add_argument("--index", type=int, default=1, help="倒数第几条视频，默认 1")
    parser.add_argument("--ask", default="评论区在说什么", help="AI抖音 面板里追问的问题")
    parser.add_argument("--dump", action="store_true", help="落盘整页文本方便排查")
    args = parser.parse_args()
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable, *sys.argv])
    if not args.title and not args.url:
        raise SystemExit("--title 或 --url 至少给一个")
    print(json.dumps(asyncio.run(run(args.title, args.url, max(1, args.index), args.dump, args.ask)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
