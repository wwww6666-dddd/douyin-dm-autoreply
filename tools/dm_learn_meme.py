#!/usr/bin/env python
"""把聊天里学到的梗存进本地词库（和 dsh-memewiki 一起检索）。

用法：
  dm_learn_meme.py add --term "典中典" --usage "对方说套话时回一句，表示太典型了" --example "你这也太典了"
  dm_learn_meme.py import --from persona-samples.json --min-count 2
  dm_learn_meme.py list
  dm_learn_meme.py remove --term "典中典"
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

STATE = Path(__file__).resolve().parents[1] / "_shared/state/douyin-dm"
LEARNED = STATE / "memes-learned.json"


def load() -> dict:
    try:
        return json.loads(LEARNED.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 1, "items": []}


def save(data: dict) -> None:
    data["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    LEARNING = STATE
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = LEARNED.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(LEARNED)


def upsert(data: dict, item: dict) -> str:
    term = item["term"].strip()
    for old in data.setdefault("items", []):
        if old.get("term") == term:
            old.update({k: v for k, v in item.items() if v})
            old["count"] = int(old.get("count") or 1) + 1
            return "updated"
    item["count"] = int(item.get("count") or 1)
    item["added_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    data["items"].append(item)
    return "added"


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add")
    p.add_argument("--term", required=True)
    p.add_argument("--usage", default="")
    p.add_argument("--summary", default="")
    p.add_argument("--aliases", default="")
    p.add_argument("--tags", default="")
    p.add_argument("--polarity", choices=["褒义", "中性", "贬义"], default="中性", help="梗的褒贬语气")
    p.add_argument("--example", action="append", default=[])
    p.add_argument("--unsafe", action="store_true", help="标记为不适合开玩笑")

    p = sub.add_parser("import")
    p.add_argument("--from", dest="src", required=True)
    p.add_argument("--min-count", type=int, default=2)

    p = sub.add_parser("list")
    p = sub.add_parser("remove")
    p.add_argument("--term", required=True)

    args = ap.parse_args()
    data = load()

    if args.cmd == "list":
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    if args.cmd == "remove":
        before = len(data.get("items", []))
        data["items"] = [x for x in data.get("items", []) if x.get("term") != args.term]
        save(data)
        print(json.dumps({"ok": True, "removed": before - len(data["items"])}, ensure_ascii=False))
        return

    if args.cmd == "add":
        item = {
            "term": args.term.strip(),
            "usage": args.usage.strip(),
            "summary": args.summary.strip(),
            "aliases": [x.strip() for x in args.aliases.replace("|", ",").split(",") if x.strip()],
            "tags": [x.strip() for x in args.tags.replace("|", ",").split(",") if x.strip()],
            "examples": [x for x in args.example if x.strip()],
            "polarity": args.polarity,
            "safe_for_joke": not args.unsafe,
            "source": "manual_from_chat",
        }
        action = upsert(data, item)
        save(data)
        print(json.dumps({"ok": True, "action": action, "term": item["term"], "total": len(data["items"])}, ensure_ascii=False))
        return

    src = Path(args.src)
    if not src.exists():
        raise SystemExit(f"not found: {src}")
    samples = json.loads(src.read_text(encoding="utf-8"))
    cand = (samples.get("meme_candidates") or {})
    added = 0
    for item in cand.get("meme_hits") or []:
        if int(item.get("count") or 0) < args.min_count:
            continue
        upsert(data, {
            "term": item.get("term") or "",
            "usage": item.get("usage") or "",
            "summary": item.get("summary") or "",
            "examples": item.get("examples") or [],
            "tags": ["聊天学到"],
            "safe_for_joke": True,
            "source": "persona_learn",
        })
        added += 1
    for item in cand.get("repeated_phrases") or []:
        if int(item.get("count") or 0) < max(args.min_count, 3):
            continue
        upsert(data, {
            "term": item.get("term") or "",
            "usage": "聊天里反复出现的说法，按语境用",
            "examples": item.get("examples") or [],
            "tags": ["口头禅"],
            "safe_for_joke": True,
            "source": "persona_learn",
        })
        added += 1
    save(data)
    print(json.dumps({"ok": True, "imported": added, "total": len(data.get("items", []))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
