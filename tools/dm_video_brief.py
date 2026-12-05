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
DONE.mkdir(parents=True, exist_ok=True)


def _clean_lines(lines: list[str]) -> list[str]:
    out = []
    for t in lines or []:
        t = (t or "").strip()
        if not t or t.startswith("以上内容由AI生成"):
            continue
        if t.startswith(("想看", "要不要", "需要我", "如果你")):
            continue
        out.append(t)
    while out and len(out[-1]) <= 30 and out[-1].endswith(("？", "?")):
        out.pop()
    return out


def build_brief(event: dict, result: dict) -> dict:
    panel = _clean_lines(result.get("ai_panel") or [])
    raw = panel[0] if panel else ""
    topic = re.split(r"(?<=。)", raw)[0][:120] if raw else ""
    points = ([raw[len(topic):].strip()] if raw[len(topic):].strip() else []) + panel[1:6]
    comments = _clean_lines((result.get("ai_comments") or "").splitlines())[:8]
    # 面板拿不到真实评论时会输出“没拿到/只能推测”，这种不能当评论区用
    joined = "".join(comments)
    comment_ok = bool(comments) and not any(
        k in joined for k in ("没有拿到具体", "只能看到视频本身", "只是推测", "不是评论区实际", "把评论截图")
    )
    if not comment_ok:
        comments = []
    hint = []
    if topic:
        hint.append("先接住视频讲的事，再补一个你自己的感受")
    if comments:
        hint.append("评论区可以挑一个具体的点聊，别复述整段")
    return {
        "ok": bool(panel or comments),
        "event_id": event.get("event_id") or event.get("message_id") or "",
        "title": event.get("title") or "",
        "item_id": event.get("item_id") or result.get("item_id") or "",
        "card_title": event.get("card_title") or "",
        "topic": topic,
        "points": points,
        "comments": comments,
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
    item_id = args.item_id or event.get("item_id") or ""
    if not item_id and args.url:
        m = re.search(r"(?:video|note)/(\d{15,20})|modal_id=(\d{15,20})", args.url)
        item_id = next((g for g in (m.groups() if m else ()) if g), "")
    if not item_id:
        return {"ok": False, "error": "no_item_id", "event_id": args.event}
    result = await video_run(title=event.get("title") or args.title, url=f"https://www.douyin.com/video/{item_id}", index=1, dump=False)
    brief = build_brief(event, result)
    if args.event:
        (DONE / f"{args.event}.json").write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
        src = VIDEO / f"{args.event}.json"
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
