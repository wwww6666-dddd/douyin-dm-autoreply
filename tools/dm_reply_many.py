#!/usr/bin/env python
"""批量写回复；明确不该回的（triage=skip/needs_human）默认拒绝。

plan.json 支持两种格式，可混用：
[
  {"event": "123", "reply": "回什么"},
  {"event": "proactive-xxx", "messages": [
      {"type": "text", "text": "醒没"},
      {"type": "emoji", "name": "续火花"},
      {"type": "sticker", "index": 4}
  ]}
]
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_triage import triage_event
from dm_style import check_messages

QUEUE = Path(ROOT / "_shared/state/douyin-dm/queue")
PENDING = QUEUE / "pending"
OUTBOX = QUEUE / "outbox"
REPLIES = QUEUE / "replies"


def normalize(messages: list[dict]) -> list[dict]:
    out = []
    for msg in messages:
        typ = (msg.get("type") or "text").lower()
        if typ == "text":
            text = (msg.get("text") or "").strip()
            if text:
                out.append({"type": "text", "text": text})
        elif typ == "emoji":
            name = (msg.get("name") or "").strip()
            if name:
                out.append({"type": "emoji", "name": name})
        elif typ == "sticker":
            try:
                out.append({"type": "sticker", "index": int(msg.get("index"))})
            except Exception:
                continue
    return out


def resolve(raw: str) -> tuple[Path | None, bool]:
    path = Path(raw)
    if path.exists():
        return path, path.parent.name == "outbox"
    if not path.suffix:
        p = PENDING / f"{path.name}.json"
        if p.exists():
            return p, False
        p = OUTBOX / f"{path.name}.json"
        if p.exists():
            return p, True
    return None, False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    parser.add_argument("--force", action="store_true", help="明确知道自己在做什么时，强制写回复")
    parser.add_argument("--admin-ok", action="store_true", help="管理员已经明确说可以回，才允许越过“没火花先问”限制")
    parser.add_argument("--cold-ok", action="store_true", help="确认要接冷会话，才允许越过老会话限制")
    args = parser.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    written = []
    for item in plan:
        raw = str(item.get("event") or "").strip()
        if not raw:
            continue
        path, proactive = resolve(raw)
        if not path:
            written.append({"event": raw, "ok": False, "error": "event_not_found"})
            continue
        event = json.loads(path.read_text(encoding="utf-8"))
        if proactive:
            triage = {"action": "proactive", "reason": event.get("reason") or "主动消息"}
            title = event.get("title") or ""
        else:
            triage = triage_event(event)
            if triage.get("ask_admin") and not args.admin_ok:
                written.append(
                    {
                        "event": str(path),
                        "ok": False,
                        "error": "ask_admin",
                        "triage": triage,
                    }
                )
                continue
            if triage.get("cold_session") and not args.cold_ok:
                written.append(
                    {
                        "event": str(path),
                        "ok": False,
                        "error": "cold_session",
                        "triage": triage,
                    }
                )
                continue
            if not triage.get("auto_reply_allowed", True) and not args.force:
                written.append({"event": str(path), "ok": False, "error": "auto_reply_blocked", "triage": triage})
                continue
            if triage.get("action") in ("skip", "needs_human") and not args.force:
                written.append({"event": str(path), "ok": False, "error": "triage_blocked", "triage": triage})
                continue
            title = event.get("title") or ""

        messages = item.get("messages")
        if not messages:
            reply = (item.get("reply") or "").strip()
            messages = [{"type": "text", "text": reply}] if reply else []
        messages = normalize(messages)
        if not messages:
            written.append({"event": str(path), "ok": False, "error": "empty_messages"})
            continue
        hits = check_messages(messages)
        if hits and not args.force:
            written.append({"event": str(path), "ok": False, "error": "robot_talk", "terms": hits})
            continue

        summary = " / ".join(
            (m.get("text") or "") if m["type"] == "text" else f"[{m['type']}:{m.get('name') or m.get('index')}]"
            for m in messages
        )
        eid = path.stem
        out = {
            "event_id": eid,
            "title": title,
            "reply": summary,
            "messages": messages,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "triage_action": triage.get("action"),
        }
        if proactive:
            out["proactive"] = True
            out["kind"] = event.get("kind") or "partner_chat"
            out["outbox_id"] = eid
        target = REPLIES / f"{eid}.json"
        target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append({"event": str(path), "ok": True, "reply_file": str(target), "messages": len(messages)})

    print(json.dumps({"ok": True, "written": written}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
