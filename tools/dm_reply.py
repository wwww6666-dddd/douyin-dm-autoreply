#!/usr/bin/env python
"""写入一条待发送回复；支持多条文字/快捷表情/账号表情包。

事件可以是 pending 事件，也可以是 proactive outbox 任务：
  dm_reply.py --event 123 --reply "在呢"
  dm_reply.py --event 123 --reply "刚看到" --emoji "续火花"
  dm_reply.py --event 123 --message '{"type":"text","text":"哈哈"}' \
      --message '{"type":"sticker","index":4}'
  dm_reply.py --event proactive-xxx --reply "醒没"
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_triage import triage_event
from dm_style import check_messages

STATE = Path(ROOT / "_shared/state/douyin-dm")
PENDING = STATE / "queue" / "pending"
OUTBOX = STATE / "queue" / "outbox"
REPLIES = STATE / "queue" / "replies"
REPLIES.mkdir(parents=True, exist_ok=True)


def parse_message(raw: str) -> dict | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except Exception:
            return None
    return {"type": "text", "text": raw}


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, help="pending 事件或 proactive outbox 任务")
    parser.add_argument("--reply", action="append", default=[], help="一条文字消息，可重复，按顺序")
    parser.add_argument("--message", action="append", default=[], help="JSON 消息，可重复，按顺序")
    parser.add_argument("--emoji", action="append", default=[], help="快捷表情名，如 续火花/比心")
    parser.add_argument("--sticker", action="append", type=int, default=[], help="账号表情包编号，可重复")
    parser.add_argument("--force", action="store_true", help="明确知道自己在做什么时，强制写回复")
    parser.add_argument("--admin-ok", action="store_true", help="管理员已经明确说可以回，才允许越过“没火花先问”限制")
    parser.add_argument("--cold-ok", action="store_true", help="确认要接冷会话，才允许越过老会话限制")
    args = parser.parse_args()

    path, proactive = resolve(args.event)
    if not path:
        raise SystemExit(f"event not found: {args.event}")

    event = json.loads(path.read_text(encoding="utf-8"))
    if proactive:
        triage = {"action": "proactive", "reason": event.get("reason") or "主动消息"}
        title = event.get("title") or ""
    else:
        triage = triage_event(event)
        # 没火花：必须管理员点头；冷会话：必须显式 --cold-ok；两者都不能被 --force 绕过
        if triage.get("ask_admin") and not args.admin_ok:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "ask_admin",
                        "triage": triage,
                        "hint": "这个会话没有火花计数，也不是手动熟人；先问管理员，确认要回再加 --admin-ok",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(6)
        if triage.get("cold_session") and not args.cold_ok:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "cold_session",
                        "triage": triage,
                        "hint": "老会话/长期没来往，默认不回；确认要接再加 --cold-ok",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(5)
        if not triage.get("auto_reply_allowed", True) and not args.force:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "auto_reply_blocked",
                        "triage": triage,
                        "hint": "只自动回对象和亮火花好友；陌生人/无火花会话先人工判断，确认要回再加 --force",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(3)
        if triage.get("action") in ("skip", "needs_human") and not args.force:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "triage_blocked",
                        "triage": triage,
                        "hint": "这条已判为不该自动回；用 dm_skip.py 归档，或确认后加 --force",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(2)
        title = event.get("title") or ""

    messages = [m for m in (parse_message(x) for x in args.message) if m]
    for text in args.reply:
        if text.strip():
            messages.insert(len([m for m in messages if m.get("type") == "text"]), {"type": "text", "text": text.strip()})
    messages.extend({"type": "emoji", "name": x} for x in args.emoji if x.strip())
    messages.extend({"type": "sticker", "index": x} for x in args.sticker)
    messages = normalize(messages)
    if not messages:
        raise SystemExit("empty messages")
    hits = check_messages(messages)
    if hits and not args.force:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "robot_talk",
                    "terms": hits,
                    "hint": "这句像机器播报，换成真人说话；确实要发再加 --force",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        raise SystemExit(4)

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
    print(json.dumps({"ok": True, "reply_file": str(target), "event": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
