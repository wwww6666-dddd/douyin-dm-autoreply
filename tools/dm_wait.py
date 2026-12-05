#!/usr/bin/env python
"""阻塞等待下一条值得回复的私信，输出事件 JSON。

默认会把 triage=skip 的已收尾消息归档到 queue/skipped，不打扰值守 Agent；
加 --no-auto-skip 可以保留并返回它们（调试用）。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_skip import archive
from dm_triage import triage_event

STATE = Path(ROOT / "_shared/state/douyin-dm")
PENDING = STATE / "queue" / "pending"
OUTBOX = STATE / "queue" / "outbox"
REPLIES = STATE / "queue" / "replies"


def load(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--no-auto-skip", action="store_true", help="返回 triage=skip 的消息，不自动归档")
    args = parser.parse_args()

    deadline = time.time() + args.timeout
    auto_skipped = 0
    priority = {"reply": 0, "review": 1, "needs_human": 2}
    while time.time() < deadline:
        candidates = []
        for path in PENDING.glob("*.json"):
            if (REPLIES / path.name).exists():
                continue
            event = load(path)
            if not event:
                continue
            triage = triage_event(event)
            if triage.get("action") == "skip" and not args.no_auto_skip:
                result = archive(path, triage.get("reason") or "skip", "wait-auto")
                if result.get("ok"):
                    auto_skipped += 1
                continue
            candidates.append((priority.get(triage.get("action"), 9), path.stat().st_mtime, path, event, triage))
        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1]))
            _, _, path, event, triage = candidates[0]
            print(
                json.dumps(
                    {"event_path": str(path), "event": event, "triage": triage, "auto_skipped": auto_skipped},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        for path in sorted(OUTBOX.glob("*.json"), key=lambda p: p.stat().st_mtime):
            if (REPLIES / path.name).exists():
                continue
            task = load(path)
            if not task:
                continue
            print(
                json.dumps(
                    {
                        "event_path": str(path),
                        "event": task,
                        "task": task,
                        "proactive": True,
                        "triage": {
                            "action": "spark" if task.get("kind") == "spark_renew" else "proactive",
                            "reason": task.get("reason") or "主动消息",
                        },
                        "auto_skipped": auto_skipped,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        time.sleep(1)
    print(
        json.dumps(
            {"event_path": None, "event": None, "timeout": True, "auto_skipped": auto_skipped},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
