#!/usr/bin/env python
"""拿不准时问管理员：把“要不要回/怎么回”发给管理员，等他一句话再决定。

管理员是 persona.json 里 admin（兼容旧 owner）指定的账号；不设管理员也能用，
但 ask 会返回 no_admin，这时应改用 dm_needs_human.py 挂起。

用法：
  dm_admin.py status
  dm_admin.py ask --event 7715... --question "对方原话" --draft "我准备这么回"
  dm_admin.py waiting
  dm_admin.py answer --event <管理员回复的 pending 路径或 id> [--text "回"]
  dm_admin.py cancel --ask <event_id>
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

from dm_persona import load

STATE = Path(__file__).resolve().parents[1] / "_shared/state/douyin-dm"
QUEUE = STATE / "queue"
PENDING = QUEUE / "pending"
REPLIES = QUEUE / "replies"
SKIPPED = QUEUE / "skipped"
ASKS = QUEUE / "admin_ask"

for d in (ASKS, REPLIES, SKIPPED):
    d.mkdir(parents=True, exist_ok=True)

YES = {"回", "可以", "行", "好", "嗯", "发", "回吧", "同意", "1", "对", "就这么回", "ok", "OK"}
NO = {"不回", "别回", "不用回", "算了", "先不回", "0", "不行", "别发", "不用"}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def admin_conf() -> tuple[bool, str, list[str]]:
    p = load()
    for key in ("admin", "owner"):
        o = p.get(key) or {}
        if isinstance(o, dict) and o.get("title") and o.get("enabled", True):
            return True, str(o["title"]).strip(), [str(x) for x in (o.get("aliases") or [])]
    return False, "", []


def resolve_event(raw: str) -> Path | None:
    p = Path(raw)
    if p.exists():
        return p
    q = PENDING / f"{p.stem}.json"
    return q if q.exists() else None


def write_reply(event_id: str, title: str, text: str, source: str) -> Path:
    out = {
        "event_id": event_id,
        "title": title,
        "reply": text,
        "messages": [{"type": "text", "text": text}],
        "created_at": now(),
        "triage_action": source,
    }
    target = REPLIES / f"{event_id}.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def send_admin(message: str, ask_id: str) -> Path:
    ok, title, _ = admin_conf()
    if not ok:
        raise SystemExit("no_admin")
    out = {
        "event_id": f"adminask-{ask_id}",
        "title": title,
        "proactive": True,
        "reply": message,
        "messages": [{"type": "text", "text": message}],
        "created_at": now(),
        "triage_action": "admin_ask",
    }
    target = REPLIES / f"adminask-{ask_id}.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def cmd_ask(args) -> dict:
    ok, admin_title, _ = admin_conf()
    if not ok:
        return {"ok": False, "error": "no_admin", "hint": "没设置管理员；用 dm_needs_human.py 挂起，等本人处理"}
    event_path = resolve_event(args.event)
    if not event_path:
        return {"ok": False, "error": "event_not_found"}
    event = json.loads(event_path.read_text(encoding="utf-8"))
    title = event.get("title") or ""
    if title == admin_title:
        return {"ok": False, "error": "event_is_admin"}
    ask_id = event_path.stem
    ask_path = ASKS / f"{ask_id}.json"
    if ask_path.exists():
        old = json.loads(ask_path.read_text(encoding="utf-8"))
        if old.get("status") == "waiting":
            return {"ok": True, "ask": old, "note": "已经问过，等管理员回复"}

    question = (args.question or event.get("text") or "").strip()
    draft = (args.draft or "").strip()
    ask = {
        "ask_id": ask_id,
        "event_id": ask_id,
        "title": title,
        "question": question[:500],
        "draft": draft[:500],
        "reason": args.reason or "uncertain",
        "admin": admin_title,
        "status": "waiting",
        "created_at": now(),
    }
    if not args.dry_run:
        ask_path.write_text(json.dumps(ask, ensure_ascii=False, indent=2), encoding="utf-8")
    msg = (
        f"【帮我拿个主意】{title} 发来：\n{question[:300]}\n"
        f"我想回：{draft[:300] if draft else '还没想好'}\n"
        "回不回？直接说「回」或「不回」；想改就发你要我说的话。"
    )
    if args.dry_run:
        return {"ok": True, "dry_run": True, "message": msg}
    reply_path = send_admin(msg, ask_id)
    return {"ok": True, "ask": ask, "ask_path": str(ask_path), "queued": str(reply_path)}


def parse_answer(text: str) -> tuple[str, str]:
    t = (text or "").strip().strip("。.!！~～")
    if t in NO or any(t.startswith(x) for x in ("不回", "别回", "不用回", "算了", "别发")):
        return "rejected", ""
    if t in YES or t.startswith("回") or t.startswith("可以") or t.startswith("行"):
        return "approved", ""
    for prefix in ("你就说", "你就回", "改成", "回："):
        if t.startswith(prefix):
            return "custom", t[len(prefix):].strip(" ：:，,")
    return "custom", t


def skip_event(path: Path | None) -> None:
    if path and path.exists():
        shutil.move(str(path), str(SKIPPED / path.name))


def cmd_answer(args) -> dict:
    event_path = resolve_event(args.event) if args.event else None
    if args.event and not event_path:
        return {"ok": False, "error": "event_not_found"}
    event = json.loads(event_path.read_text(encoding="utf-8")) if event_path else {}
    ok, admin_title, aliases = admin_conf()
    if event and (not ok or event.get("title") not in ({admin_title, *aliases})):
        return {"ok": False, "error": "not_admin", "title": event.get("title")}
    text = (args.text or event.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "empty_answer"}
    asks = sorted(ASKS.glob("*.json"), key=lambda p: p.stat().st_mtime)
    waiting = []
    for p in asks:
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("status") == "waiting":
            waiting.append((p, a))
    if not waiting:
        return {"ok": False, "error": "no_waiting_ask", "admin_text": text}
    ask_path, ask = waiting[0]
    decision, custom = parse_answer(text)
    ask["answer"] = text
    ask["answered_at"] = now()

    result = {"ok": True, "ask_id": ask["ask_id"], "decision": decision, "admin_text": text}
    original = PENDING / f"{ask['event_id']}.json"
    if decision == "rejected":
        ask["status"] = "rejected"
        skip_event(event_path)
        result["action"] = "skip_original"
    else:
        reply_text = custom or ask.get("draft") or ""
        if not reply_text:
            ask["status"] = "needs_text"
            result.update({"ok": False, "error": "empty_draft", "hint": "管理员同意了，但草稿为空；再问他具体怎么说"})
        elif not original.exists():
            ask["status"] = "expired"
            result["action"] = "original_gone"
            skip_event(event_path)
        else:
            ask["status"] = "approved"
            reply_path = write_reply(ask["event_id"], ask["title"], reply_text, "admin_approved")
            result.update({"action": "reply_queued", "reply": reply_text, "reply_path": str(reply_path)})
            skip_event(event_path)
    ask_path.write_text(json.dumps(ask, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def cmd_waiting(_args) -> dict:
    items = []
    for p in sorted(ASKS.glob("*.json")):
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("status") == "waiting":
            items.append({k: a.get(k) for k in ("ask_id", "title", "question", "draft", "created_at")})
    return {"ok": True, "count": len(items), "items": items}


def cmd_cancel(args) -> dict:
    p = ASKS / f"{args.ask}.json"
    if not p.exists():
        return {"ok": False, "error": "ask_not_found"}
    a = json.loads(p.read_text(encoding="utf-8"))
    a["status"] = "cancelled"
    a["cancelled_at"] = now()
    p.write_text(json.dumps(a, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "ask_id": args.ask, "status": "cancelled"}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("waiting")

    p = sub.add_parser("ask")
    p.add_argument("--event", required=True)
    p.add_argument("--question", default="")
    p.add_argument("--draft", default="")
    p.add_argument("--reason", default="uncertain")
    p.add_argument("--dry-run", action="store_true", help="只打印要发给管理员的话，不落盘不发送")

    p = sub.add_parser("answer")
    p.add_argument("--event", default="")
    p.add_argument("--text", default="")

    p = sub.add_parser("cancel")
    p.add_argument("--ask", required=True)

    args = ap.parse_args()
    if args.cmd == "status":
        ok, title, aliases = admin_conf()
        print(json.dumps({"ok": True, "enabled": ok, "title": title, "aliases": aliases, "waiting": cmd_waiting(args)["count"]}, ensure_ascii=False, indent=2))
    elif args.cmd == "waiting":
        print(json.dumps(cmd_waiting(args), ensure_ascii=False, indent=2))
    elif args.cmd == "ask":
        print(json.dumps(cmd_ask(args), ensure_ascii=False, indent=2))
    elif args.cmd == "answer":
        print(json.dumps(cmd_answer(args), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(cmd_cancel(args), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
