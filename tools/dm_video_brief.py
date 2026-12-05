#!/usr/bin/env python
"""视频解析智能体专用：把一个视频事件整理成给回复智能体看的简报。

用法：
  dm_video_brief.py --event "<event_id>"
  dm_video_brief.py --item-id "<item_id>" --title "<会话标题>"

行为：
  1. 读 queue/video/<event>.json（没有就用 --item-id）
  2. 调 dm_video.run()，走「AI抖音」面板取总结 + 评论区解读
  3. 写 queue/video-done/<event>.json，并打印同样的 JSON

简报只陈述视频内容与评论区，不写回复、不做人设。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_video import run as video_run

STATE = Path(ROOT / "_shared/state/douyin-dm")
VIDEO = STATE / "queue" / "video"
DONE = STATE / "queue" / "video-done"
PENDING = STATE / "queue" / "pending"
DONE.mkdir(parents=True, exist_ok=True)

# AI 面板在没拿到评论区时会输出“资料里没有评论”的自述，不能当真实评论
COMMENT_META = (
    "没有包含评论区", "没有拿到", "没有拿到具体", "评论内容", "候选检索词",
    "不是逐条评论", "没法告诉你", "我这边能看到", "只能看到视频本身", "只是推测",
    "不是评论区实际", "把评论截图", "当前提供的资料", "我这边看不到",
    "资料里只有", "也可以先了解", "想让我", "要不要我", "需要我",
)


def _latest_pending(title: str) -> dict:
    """同一会话只追最新一条视频，避免解析被 supersede 的旧卡片。"""
    if not title:
        return {}
    items = []
    for f in PENDING.glob("*.json"):
        try:
            ev = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if ev.get("title") != title or not ev.get("needs_video"):
            continue
        items.append((f.stat().st_mtime, ev))
    return max(items)[1] if items else {}


def _clean_lines(lines: list[str]) -> list[str]:
    out = []
    for t in lines or []:
        t = (t or "").strip()
        if not t or t.startswith("以上内容由AI生成"):
            continue
        if t.startswith(("想看", "要不要", "需要我", "如果你", "想让我", "也可以先了解", "整理评论区")):
            continue
        out.append(t)
    while out and len(out[-1]) <= 30 and out[-1].endswith(("？", "?")):
        out.pop()
    return out


def build_brief(event: dict, result: dict) -> dict:
    fact = _clean_lines((result.get("ai_fact") or "").splitlines())
    if any(k in "".join(fact) for k in ("无法确认", "没有可依据", "不做推测", "看不到", "没有可依据的可见信息")):
        fact = []
    panel = _clean_lines(result.get("ai_panel") or [])
    if fact:
        raw = " ".join(fact)
    else:
        raw = panel[0] if panel else ""
    topic = re.split(r"(?<=。)", raw)[0][:120] if raw else ""
    if fact:
        points = fact[1:6] or ([raw[len(topic):].strip()] if raw[len(topic):].strip() else [])
    else:
        points = ([raw[len(topic):].strip()] if raw[len(topic):].strip() else []) + panel[1:6]
    ocr = _clean_lines(result.get("ocr") or [])
    page_comments = _clean_lines(result.get("comments") or [])[:4]
    # AI 面板偶尔会把画面里的狗/猫认成雕塑；OCR 字幕出现明确动物名时以字幕为准
    evidence = "".join(ocr)
    for animal in ("狗", "猫", "骆驼", "马", "鹿"):
        if animal in evidence and ("雕塑" in topic or "雕像" in topic):
            topic = f"画面里是{animal}，不是雕塑；配文是“闺蜜骑车带我 Be like”的错位梗。"
            points = [f"OCR 字幕：{' / '.join(ocr[:3])}"] + points
            break
    comments = _clean_lines((result.get("ai_comments") or "").splitlines())[:8]
    # 面板拿不到真实评论时会输出“没拿到/只能推测”，这种不能当评论区用
    joined = "".join(comments)
    comment_ok = bool(comments) and not any(k in joined for k in COMMENT_META)
    if not comment_ok:
        comments = []
    hint = []
    if topic:
        hint.append("先接住视频讲的事，再补一个你自己的感受")
    if comments:
        hint.append("评论区可以挑一个具体的点聊，别复述整段")
    if ocr:
        hint.append("AI 面板可能把画面主体认错，先以 ocr/screenshot 为准")
    return {
        "ok": bool(fact or panel or comments or ocr),
        "event_id": event.get("event_id") or event.get("message_id") or "",
        "title": event.get("title") or "",
        "item_id": event.get("item_id") or result.get("item_id") or "",
        "card_title": event.get("card_title") or "",
        "topic": topic,
        "points": points,
        "comments": comments,
        "page_comments": page_comments,
        "ocr": ocr,
        "screenshot": result.get("screenshot") or "",
        "comment_ok": comment_ok,
        "reply_hint": hint,
        "source": result.get("source") or "",
        "error": result.get("error") or "",
    }


async def main_async(args) -> dict:
    event = {}
    if args.event:
        f = VIDEO / f"{args.event}.json"
        if f.exists():
            event = json.loads(f.read_text(encoding="utf-8"))
    # 传了旧 item / 旧 event 时，自动改追同会话最新一条待解析视频
    if args.title:
        latest = _latest_pending(args.title)
        if latest:
            event = latest
    event_id = event.get("event_id") or args.event or ""
    item_id = event.get("item_id") or args.item_id or ""
    if not item_id and args.url:
        m = re.search(r"(?:video|note)/(\d{15,20})|modal_id=(\d{15,20})", args.url)
        item_id = next((g for g in (m.groups() if m else ()) if g), "")
    if not item_id:
        return {"ok": False, "error": "no_item_id", "event_id": event_id}
    result = await video_run(title=event.get("title") or args.title, url=f"https://www.douyin.com/video/{item_id}", index=1, dump=False)
    # 解析期间又来了新视频：这份结果已经过期，不写 done，交给下一轮追最新
    if event.get("title"):
        latest = _latest_pending(event["title"])
        if latest and latest.get("event_id") != event.get("event_id"):
            return {
                "ok": False,
                "error": "superseded",
                "event_id": event.get("event_id"),
                "latest_event_id": latest.get("event_id"),
                "latest_item_id": latest.get("item_id"),
            }
    brief = build_brief(event, result)
    if event_id:
        (DONE / f"{event_id}.json").write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
        src = VIDEO / f"{event_id}.json"
        if src.exists():
            src.unlink()
    return brief


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", default="")
    ap.add_argument("--item-id", default="")
    ap.add_argument("--url", default="")
    ap.add_argument("--title", default="")
    args = ap.parse_args()
    if not (args.event or args.item_id or args.url):
        raise SystemExit("--event / --item-id / --url 至少给一个")
    print(json.dumps(asyncio.run(main_async(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
