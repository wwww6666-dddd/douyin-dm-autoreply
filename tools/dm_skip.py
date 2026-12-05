#!/usr/bin/env python
"""把“不值得回/已收尾”的 pending 事件移到 queue/skipped，保留原因，不删除。

用法：
  dm_skip.py --event <id或路径> --reason "对方已收尾"
  dm_skip.py --all-skip          # 把 triage=skip 的全部归档
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_triage import triage_event

STATE = Path(ROOT / "_shared/state/douyin-dm")
QUEUE = STATE / "queue"
PENDING = QUEUE / "pending"
REPLIES = QUEUE / "replies"
SKIPPED = QUEUE / "skipped"
LOG = STATE / "log.jsonl"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(payload: dict) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def archive(path: Path, reason: str, source: str = "manual") -> dict:
    """归档一条 pending；如果已有待发回复则拒绝，避免“回复又发出去”。"""
    if not path.exists():
        return {"ok": False, "id": path.stem, "error": "event_not_found"}
    if (REPLIES / path.name).exists():
        return {"ok": False, "id": path.stem, "error": "reply_exists"}
    event = load(path)
    if not event:
        return {"ok": False, "id": path.stem, "error": "bad_event"}
    triage = triage_event(event)
    event["skip_reason"] = reason or triage.get("reason") or "skip"
    event["skipped_at"] = now_iso()
    event["skip_source"] = source
    event["triage"] = triage
    SKIPPED.mkdir(parents=True, exist_ok=True)
    target = SKIPPED / path.name
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    path.unlink(missing_ok=True)
    log({"event": "skipped", "id": path.stem, "title": event.get("title"), "reason": event["skip_reason"], "source": source})
    return {"ok": True, "id": path.stem, "title": event.get("title"), "reason": event["skip_reason"]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", help="事件文件路径或 message_id")
    parser.add_argument("--reason", default="")
    parser.add_argument("--all-skip", action="store_true", help="归档所有 triage=skip 的 pending")
    args = parser.parse_args()

    if args.all_skip:
        results = []
        for path in sorted(PENDING.glob("*.json"), key=lambda p: p.stat().st_mtime):
            triage = triage_event(load(path))
            if triage.get("action") != "skip":
                continue
            results.append(archive(path, triage.get("reason") or "skip", "all-skip"))
        print(json.dumps({"ok": True, "archived": results}, ensure_ascii=False, indent=2))
        return

    if not args.event:
        parser.error("--event or --all-skip is required")
    path = Path(args.event)
    if not path.exists():
        path = PENDING / f"{args.event}.json"
    print(json.dumps(archive(path, args.reason, "manual"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
