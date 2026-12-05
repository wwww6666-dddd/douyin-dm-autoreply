#!/usr/bin/env python
"""等待一条回复的发送结果。"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

QUEUE = Path(ROOT / "_shared/state/douyin-dm/queue")
WATCH = ["sent", "failed", "stale", "orphan", "needs_human"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True)
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()

    eid = Path(args.event).stem
    reply_path = QUEUE / "replies" / f"{eid}.json"
    reply_mtime = reply_path.stat().st_mtime if reply_path.exists() else 0.0
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        candidates = []
        for name in WATCH:
            path = QUEUE / name / f"{eid}.json"
            if path.exists():
                m = path.stat().st_mtime
                # 只认本次回复之后产生的终态，避免读到上一轮遗留的 failed
                if m >= reply_mtime - 0.5:
                    candidates.append((name, path, m))
        if candidates:
            # sent 优先，其次取最新
            candidates.sort(key=lambda x: (x[0] != "sent", -x[2]))
            name, path, _ = candidates[0]
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            print(json.dumps({"status": name, "event_id": eid, "data": data}, ensure_ascii=False, indent=2))
            return
        time.sleep(1)
    print(json.dumps({"status": "timeout", "event_id": eid}, ensure_ascii=False))


if __name__ == "__main__":
    main()
