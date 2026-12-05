#!/usr/bin/env python
"""只读采样抖音私信，导出本人说话风格，供 Agent 起草 persona.json。

不发送、不回复、不改队列。默认跳过群聊，只取最近 N 个单聊的最近 M 条消息。
输出：_shared/state/douyin-dm/persona-samples.json（含私信原文，仅用于人设采样）

用法：
  ../.venv/bin/python dm_persona_learn.py --limit 15 --messages 30
  ../.venv/bin/python dm_persona_learn.py --limit 3 --messages 15 --headed
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ROOT = Path(ROOT)
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(ROOT / "cache" / "playwright")

from playwright.async_api import async_playwright  # noqa: E402

from dm_memes import lookup_text  # noqa: E402

from dm_autoreply import (  # noqa: E402
    CHAT_URL,
    COOKIE,
    STATE,
    collect_messages,
    get_items,
    open_conversation,
    wait_ready,
)

OUT = STATE / "persona-samples.json"
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+"
)
PUNCT_RE = re.compile(r"[，。！？、,.!?;；:：~～\s]+")


def message_text(m: dict) -> str:
    return (m.get("text") or "").strip()


def suggest_persona(stats: dict) -> dict:
    avg = stats.get("avg_len", 0)
    if avg <= 8:
        tone = "短句、口语，像随手回微信；1 句为主，尽量 20 字以内"
    elif avg <= 15:
        tone = "口语、自然，1-2 句；不写小作文，不用客服腔"
    else:
        tone = "口语但话稍多，1-3 句；先接住对方再展开，不写客服腔"
    emoji = "偶尔一个 emoji" if stats.get("emoji_rate", 0) >= 0.15 else "基本不用 emoji"
    generic = {"哈哈", "哈哈哈", "哈哈哈哈", "收到", "好家伙", "宝宝", "v4"}
    phrases = [p for p, _ in stats.get("top_phrases", []) if 2 <= len(p) <= 4 and p not in generic][:6]
    return {
        "tone": tone,
        "emoji": emoji,
        "catchphrases": phrases,
        "examples": stats.get("examples", [])[:5],
        "note": "年龄/性别/城市/身份/关系分寸/幽默感/禁忌无法从聊天记录可靠推断，必须让用户确认或补问；不要把哈哈/好家伙/收到这类语气词当口头禅；宝宝只用于对象，不要当通用称呼；不要照抄原话。",
    }


STOP_PHRASES = {
    "在吗", "哈哈", "哈哈哈", "什么", "怎么", "这个", "那个", "就是", "可以", "不是",
    "没有", "真的", "感觉", "然后", "现在", "今天", "明天", "一个", "一下", "你们",
}


def analyze_memes(conversations: list[dict]) -> dict:
    """从聊天里找梗：词库命中 + 多人重复说的短词。"""
    incoming = []
    for c in conversations:
        for m in c["messages"]:
            if not m.get("fromMe") and m.get("type") == "text":
                t = message_text(m)
                if t:
                    incoming.append((c["title"], t))

    hits: dict[str, dict] = {}
    checked = 0
    for _title, text in incoming:
        if len(text) > 80:
            continue
        checked += 1
        try:
            rows = lookup_text(text, limit=2)
        except Exception:
            rows = []
        for row in rows:
            name = row.get("title") or ""
            if not name:
                continue
            item = hits.setdefault(name, {"term": name, "count": 0, "examples": [], "usage": row.get("usage") or row.get("summary") or ""})
            item["count"] += 1
            if len(item["examples"]) < 3 and text not in item["examples"]:
                item["examples"].append(text[:80])

    # 多人重复的短词/口头禅（不是词库也能抓到圈子黑话）
    phrase_counter: Counter = Counter()
    phrase_examples: dict[str, str] = {}
    for _title, text in incoming:
        for seg in PUNCT_RE.split(text):
            seg = seg.strip()
            if 2 <= len(seg) <= 6 and seg not in STOP_PHRASES and not EMOJI_RE.search(seg):
                phrase_counter[seg] += 1
                phrase_examples.setdefault(seg, text[:80])
    repeated = [
        {"term": k, "count": v, "examples": [phrase_examples.get(k, "")]}
        for k, v in phrase_counter.most_common(20)
        if v >= 3
    ]
    memes = sorted(hits.values(), key=lambda x: -x["count"])[:20]
    return {"checked": checked, "incoming": len(incoming), "meme_hits": memes, "repeated_phrases": repeated}


def analyze_style(conversations: list[dict], stats: dict) -> dict:
    mine = [
        m for c in conversations for m in c["messages"]
        if m.get("fromMe") and m.get("type") == "text" and message_text(m)
    ]
    texts = [message_text(m) for m in mine]
    multi = 0
    for c in conversations:
        msgs = c["messages"]
        for i in range(1, len(msgs)):
            if msgs[i].get("fromMe") and msgs[i - 1].get("fromMe"):
                multi += 1
    emoji_examples = [t for t in texts if EMOJI_RE.search(t)][:5]
    return {
        **{k: stats.get(k) for k in ("avg_len", "median_len", "p90_len", "emoji_rate", "question_rate", "top_endings", "top_phrases")},
        "multi_message_ratio": round(multi / max(1, len(mine)), 3),
        "emoji_examples": emoji_examples,
        "often_short": stats.get("avg_len", 0) <= 10,
        "summary": {
            "length": "偏短句" if stats.get("avg_len", 0) <= 10 else "中等长度" if stats.get("avg_len", 0) <= 18 else "偏长",
            "emoji": "会用 emoji" if stats.get("emoji_rate", 0) >= 0.1 else "基本不用 emoji",
            "question": "爱反问" if stats.get("question_rate", 0) >= 0.25 else "反问不多",
            "multi": "习惯连着发几条" if multi / max(1, len(mine)) >= 0.25 else "一般一条说完",
        },
    }


def analyze(conversations: list[dict]) -> dict:
    mine = [
        m
        for c in conversations
        for m in c["messages"]
        if m.get("fromMe") and m.get("type") == "text" and message_text(m)
    ]
    texts = [message_text(m) for m in mine]
    lengths = [len(t) for t in texts] or [0]
    emoji_count = sum(1 for t in texts if EMOJI_RE.search(t))
    question_count = sum(1 for t in texts if t.rstrip().endswith(("?", "？")))
    endings = Counter(t[-2:] for t in texts if len(t) >= 2).most_common(8)
    segments = []
    for t in texts:
        segments += [x for x in PUNCT_RE.split(t) if 2 <= len(x) <= 6]
    phrases = Counter(segments).most_common(10)

    examples = []
    for c in conversations:
        msgs = c["messages"]
        for i in range(1, len(msgs)):
            prev, cur = msgs[i - 1], msgs[i]
            if prev.get("fromMe") or not cur.get("fromMe"):
                continue
            them, me = message_text(prev), message_text(cur)
            if them and me:
                examples.append({"them": them[:80], "me": me[:80], "title": c["title"]})
    return {
        "my_text_count": len(texts),
        "avg_len": round(statistics.mean(lengths), 1) if texts else 0,
        "median_len": statistics.median(lengths) if texts else 0,
        "p90_len": sorted(lengths)[int(len(lengths) * 0.9) - 1] if texts else 0,
        "emoji_rate": round(emoji_count / len(texts), 3) if texts else 0,
        "question_rate": round(question_count / len(texts), 3) if texts else 0,
        "top_endings": endings,
        "top_phrases": phrases,
        "examples": examples[:30],
    }


async def collect_one(page, item: dict, max_messages: int) -> dict | None:
    ok = await open_conversation(page, item["title"])
    if not ok:
        return None
    await asyncio.sleep(0.8)
    seen: dict[str, dict] = {}
    for _ in range(4):
        try:
            msgs = await collect_messages(page)
        except Exception:
            break
        for m in msgs:
            if m.get("id"):
                seen[m["id"]] = m
        try:
            await page.mouse.move(800, 500)
            await page.mouse.wheel(0, -700)
        except Exception:
            pass
        await asyncio.sleep(0.5)
    ordered = sorted(seen.values(), key=lambda m: m.get("y", 0))
    return {
        "title": item["title"],
        "isGroup": bool(item.get("isGroup")),
        "messages": ordered[-max_messages:],
    }


async def run(args) -> dict:
    if not args.force:
        try:
            probe = subprocess.run(
                ["pgrep", "-f", "dm_bridge.py run"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if probe.returncode == 0:
                return {
                    "ok": False,
                    "error": "bridge_running",
                    "hint": "采样会点开会话，可能把未读标成已读；先停 guard 和桥接，或加 --force 强制采样",
                }
        except Exception:
            pass
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=not args.headed,
            args=["--no-first-run", "--disable-blink-features=AutomationControlled"],
        )
        try:
            context = await browser.new_context(
                ignore_https_errors=True,
                storage_state=str(COOKIE),
                viewport={"width": 1440, "height": 900},
                locale="zh-CN",
            )
            page = await context.new_page()
            await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
            if not await wait_ready(page, 45):
                return {"ok": False, "error": "chat_not_ready"}
            await asyncio.sleep(1.5)
            items = await get_items(page)
            if not args.include_groups:
                items = [x for x in items if not x.get("isGroup")]
            items = [x for x in items if x.get("title")][: args.limit]

            conversations = []
            open_failed = []
            for item in items:
                conv = await collect_one(page, item, args.messages)
                if conv:
                    conversations.append(conv)
                else:
                    open_failed.append(item.get("title", ""))

            stats = analyze(conversations)
            suggested = suggest_persona(stats)
            style_profile = analyze_style(conversations, stats)
            meme_candidates = analyze_memes(conversations)
            data = {
                "ok": True,
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source": "douyin_dm_recent_history",
                "privacy": "包含私信原文，仅用于人设采样；不要外传、不要写进回复或日志；用完删除",
                "conversation_count": len(conversations),
                "conversations": conversations,
                "debug": {"items_seen": len(items), "open_failed": open_failed},
                "stats": stats,
                "style_profile": style_profile,
                "meme_candidates": meme_candidates,
                "suggested_persona": suggested,
            }
            OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return {
                "ok": True,
                "path": str(OUT),
                "conversation_count": len(conversations),
                "items_seen": len(items),
                "open_failed": open_failed,
                "my_text_count": stats["my_text_count"],
                "avg_len": stats["avg_len"],
                "emoji_rate": stats["emoji_rate"],
                "suggested_persona": suggested,
                "style_profile": style_profile,
                "meme_candidates": {"meme_hits": meme_candidates["meme_hits"][:8], "repeated_phrases": meme_candidates["repeated_phrases"][:8]},
                "examples": stats["examples"][:5],
            }
        finally:
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=15, help="采样几个单聊")
    parser.add_argument("--messages", type=int, default=30, help="每个会话最多取几条消息")
    parser.add_argument("--include-groups", action="store_true", help="连群聊一起采样")
    parser.add_argument("--headed", action="store_true", help="显示浏览器，排查登录问题")
    parser.add_argument("--force", action="store_true", help="桥接运行中也采样（可能把未读标已读）")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
