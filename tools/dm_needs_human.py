#!/usr/bin/env python
"""把无法自动回复的私信移到 needs_human。"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STATE = Path(ROOT / "_shared/state/douyin-dm")
PENDING = STATE / "queue" / "pending"
NEEDS = STATE / "queue" / "needs_human"
NEEDS.mkdir(parents=True, exist_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True)
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()

    path = Path(args.event)
    if not path.exists():
        path = PENDING / f"{args.event}.json"
    if not path.exists():
        raise SystemExit(f"event not found: {args.event}")

    data = json.loads(path.read_text(encoding="utf-8"))
    data["needs_human_reason"] = args.reason
    data["needs_human_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    target = NEEDS / path.name
    with open(target, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    if path.exists():
        path.unlink()
    print(json.dumps({"ok": True, "path": str(target)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
