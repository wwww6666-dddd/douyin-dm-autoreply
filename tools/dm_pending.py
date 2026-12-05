#!/usr/bin/env python
"""一次性列出当前值得处理的待回复私信（含上下文与回复价值判断）。

默认不展示 triage=skip 的已收尾消息，只显示 reply/review/needs_human；
加 --all 可以看全部。本脚本只读，不发送、不移动队列。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_triage import triage_event

QUEUE = Path(ROOT / "_shared/state/douyin-dm/queue")
PENDING = QUEUE / "pending"
OUTBOX = QUEUE / "outbox"
REPLIES = QUEUE / "replies"
MEMES = QUEUE.parent / "memes-daily.json"

PRIORITY = {"spark": 0, "proactive": 0, "reply": 1, "review": 2, "needs_human": 3, "skip": 4}


def load_event(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--all", action="store_true", help="包含 triage=skip 的已收尾消息")
    args = parser.parse_args()

    files = sorted(PENDING.glob("*.json"), key=lambda p: p.stat().st_mtime)
    total = len(files)
    items = []
    counts = {"reply": 0, "review": 0, "skip": 0, "needs_human": 0, "proactive": 0}

    # 主动任务：对象太久没聊、火花续命等
    for f in sorted(OUTBOX.glob("*.json"), key=lambda p: p.stat().st_mtime):
        if (REPLIES / f.name).exists():
            continue
        task = load_event(f)
        if not task:
            continue
        kind = task.get("kind") or "partner_chat"
        counts["proactive"] += 1
        context = task.get("suggested_angles") or []
        items.append(
            {
                "event": str(f),
                "id": f.stem,
                "title": task.get("title") or "",
                "text": task.get("reason") or "",
                "type": "proactive",
                "kind": kind,
                "risks": [],
                "age_sec": int(time.time() - f.stat().st_mtime),
                "context": context,
                "triage": {
                    "action": "spark" if kind == "spark_renew" else "proactive",
                    "reason": task.get("reason") or "主动消息",
                    "is_partner": True,
                    "relationship": "partner",
                    "streak": task.get("spark") or {},
                },
                "task": task,
            }
        )

    for f in files:
        event = load_event(f)
        if not event:
            continue
        triage = triage_event(event)
        counts[triage["action"]] = counts.get(triage["action"], 0) + 1
        if triage["action"] == "skip" and not args.all:
            continue
        context = [
            f"{'我' if m.get('fromMe') else '对方'}: {(m.get('text') or '')[:100]}"
            for m in (event.get("context") or [])[-6:]
        ]
        items.append(
            {
                "event": str(f),
                "id": f.stem,
                "title": event.get("title") or "",
                "text": (event.get("text") or "")[:200],
                "type": event.get("type") or "text",
                "risks": event.get("risks") or [],
                "age_sec": int(time.time() - f.stat().st_mtime),
                "context": context,
                "triage": triage,
            }
        )

    items.sort(key=lambda x: (PRIORITY.get(x["triage"]["action"], 9), x["age_sec"]))
    items = items[: args.limit]
    memes = {}
    try:
        memes = json.loads(MEMES.read_text(encoding="utf-8"))
    except Exception:
        pass
    print(
        json.dumps(
            {
                "count": len(items),
                "total_pending": total,
                "total_outbox": sum(1 for p in OUTBOX.glob("*.json") if not (REPLIES / p.name).exists()),
                "counts": counts,
                "hidden_skip": 0 if args.all else counts.get("skip", 0),
                "memes": {
                    "date": memes.get("date"),
                    "source": memes.get("source"),
                    "kind": memes.get("kind") or "warmup",
                    "total": memes.get("total"),
                    "note": memes.get("note") or "8 条只是热身；全库用 dm_memes.py brief/lookup/search 查。",
                    "entries": (memes.get("entries") or [])[:8],
                },
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
