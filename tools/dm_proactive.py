#!/usr/bin/env python
"""主动消息与火花续命。

- 对象（persona.partner）太久没说话：生成一条 proactive 任务，交给值守 Agent 写。
- 任何好友火花离 24 小时断掉还剩 <= warn_min：直接写一条“续火花”快捷表情，桥接自动发。
- 只做调度和兜底，不写长篇内容；内容由 Agent 按记忆和当天梗库来写。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from dm_memory import context as memory_context
from dm_memory import partner as partner_config
from dm_memes import brief_text as meme_brief

STATE = Path(ROOT / "_shared/state/douyin-dm")
QUEUE = STATE / "queue"
OUTBOX = QUEUE / "outbox"
REPLIES = QUEUE / "replies"
PENDING = QUEUE / "pending"
SPARK_STATE = STATE / "spark-state.json"
MEMES_DAILY = STATE / "memes-daily.json"
PERSONA = STATE / "persona.json"
LOG = STATE / "proactive-log.jsonl"


def now() -> datetime:
    return datetime.now().astimezone()


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def slug(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", text).strip("-")[:24] or "chat"


def log(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now_iso(), **row}, ensure_ascii=False) + "\n")


def in_quiet(quiet: list[str] | None) -> bool:
    if not quiet or len(quiet) < 2:
        return False
    try:
        start = datetime.strptime(quiet[0], "%H:%M").time()
        end = datetime.strptime(quiet[1], "%H:%M").time()
    except Exception:
        return False
    t = now().time()
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def load_memes() -> list[dict]:
    data = load(MEMES_DAILY, {})
    today = now().date().isoformat()
    if data.get("date") != today:
        return []
    return [x for x in (data.get("entries") or []) if x.get("safe_for_joke", True)][:8]


def task_id(kind: str, title: str) -> str:
    raw = f"{kind}-{title}-{now().strftime('%Y%m%d%H%M')}"
    return "proactive-" + raw


def _today_tasks(kind: str, title: str) -> list[Path]:
    prefix = "proactive-"
    out = []
    today = now().date().isoformat()
    for folder in (OUTBOX, REPLIES, QUEUE / "sent"):
        for p in folder.glob("*.json"):
            try:
                d = load(p, {})
            except Exception:
                continue
            if d.get("kind") != kind or d.get("title") != title:
                continue
            if not str(d.get("created_at") or "").startswith(today):
                continue
            out.append(p)
    return out


def spark_due_entries(warn_min: int = 60) -> list[tuple[str, dict, int]]:
    state = load(SPARK_STATE, {})
    out = []
    for title, entry in state.items():
        if not entry.get("active") or not entry.get("deadline_at"):
            continue
        try:
            deadline = datetime.fromisoformat(entry["deadline_at"])
        except Exception:
            continue
        remaining = int((deadline - now()).total_seconds())
        if remaining > warn_min * 60:
            continue
        if remaining < -3600:
            continue
        last_renew = entry.get("last_renew_at")
        if last_renew:
            try:
                if (now() - datetime.fromisoformat(last_renew)).total_seconds() < 6 * 3600:
                    continue
            except Exception:
                pass
        out.append((title, entry, remaining))
    return out


def write_spark_renew(title: str, entry: dict, remaining: int) -> dict:
    today = now().date().isoformat()
    tid = f"proactive-spark-{slug(title)}-{today}"
    target = REPLIES / f"{tid}.json"
    if target.exists():
        return {"ok": True, "skipped": "already_queued", "id": tid}
    out = {
        "event_id": tid,
        "title": title,
        "proactive": True,
        "kind": "spark_renew",
        "reply": "[emoji:续火花]",
        "messages": [{"type": "emoji", "name": "续火花"}],
        "created_at": now_iso(),
        "reason": f"火花还剩 {remaining // 60} 分钟，自动续一下",
        "spark": entry,
    }
    save(target, out)
    log({"event": "spark_renew_queued", "title": title, "id": tid, "remaining_min": remaining // 60})
    return {"ok": True, "queued": str(target), "id": tid}


def build_partner_task(p: dict, reason: str) -> dict:
    title = p["title"]
    mem = memory_context(title, 24)
    memes = load_memes()
    recent_texts = [str(m.get("text") or "") for m in (mem.get("recent") or [])[-6:]]
    meme_hits = meme_brief("", context=recent_texts, limit=3)
    angles = []
    for fact in (mem.get("facts") or [])[-6:]:
        angles.append(f"她说过：{fact.get('text')}")
    for msg in (mem.get("recent") or [])[-3:]:
        if msg.get("fromMe"):
            angles.append(f"你上次说：{msg.get('text')}")
        else:
            angles.append(f"她上次说：{msg.get('text')}")
    for item in meme_hits[:2]:
        angles.append(f"相关的梗：{item.get('title')}——{(item.get('usage') or item.get('summary') or '')[:80]}（只在不冒犯时用）")
    for item in memes[:2]:
        angles.append(f"今天的梗：{item.get('title')}——{(item.get('usage') or item.get('summary') or '')[:80]}（只在不冒犯时用）")
    task = {
        "event_id": task_id("partner_chat", title),
        "title": title,
        "kind": "partner_chat",
        "reason": reason,
        "created_at": now_iso(),
        "context": {
            "memory": mem,
            "memes": memes,
            "meme_hits": meme_hits,
            "last_incoming_at": mem.get("last_incoming_at"),
            "last_outgoing_at": mem.get("last_outgoing_at"),
        },
        "suggested_angles": angles[-10:],
        "instruction": "主动聊两句，1-3 条短消息；先看她说过什么，别重复问；可以贫、可以损，但看场合；不要客服腔。",
    }
    save(OUTBOX / f"{task['event_id']}.json", task)
    log({"event": "partner_task_queued", "title": title, "id": task["event_id"], "reason": reason})
    return task


def partner_due(p: dict) -> tuple[bool, str]:
    title = p["title"]
    if not p.get("enabled") or not p.get("proactive"):
        return False, "disabled"
    if in_quiet(p.get("quiet_hours")):
        return False, "quiet_hours"
    if list(PENDING.glob("*.json")):
        for path in PENDING.glob("*.json"):
            if load(path, {}).get("title") == title:
                return False, "has_pending_reply"
    for path in OUTBOX.glob("*.json"):
        if load(path, {}).get("title") == title:
            return False, "has_outbox"
    if len(_today_tasks("partner_chat", title)) >= int(p.get("max_per_day") or 4):
        return False, "daily_limit"
    mem = memory_context(title, 5)
    spark = load(SPARK_STATE, {}).get(title) or {}
    last_out = mem.get("last_outgoing_at") or spark.get("last_self_at")
    last_in = mem.get("last_incoming_at") or spark.get("last_incoming_at") or spark.get("last_message_at")
    if last_in and (not last_out or last_in > last_out):
        return False, "she_spoke_last"
    base = last_out
    if not base:
        return True, "never_chatted"
    try:
        gap = (now() - datetime.fromisoformat(base)).total_seconds() / 60
    except Exception:
        return False, "bad_time"
    if gap < int(p.get("min_gap_min") or 180):
        return False, f"gap_{int(gap)}m"
    return True, "idle"


def tick() -> dict:
    QUEUE.mkdir(parents=True, exist_ok=True)
    OUTBOX.mkdir(parents=True, exist_ok=True)
    REPLIES.mkdir(parents=True, exist_ok=True)
    p = partner_config()
    result = {"at": now_iso(), "spark": [], "partner": None}

    # 1) 所有好友：火花快断就自动发“续火花”表情
    try:
        persona = load(PERSONA, {})
        warn = int((persona.get("spark") or {}).get("warn_min") or p.get("spark_warn_min") or 60)
    except Exception:
        warn = 60
    for title, entry, remaining in spark_due_entries(warn):
        if p.get("title") and title == p["title"] and not p.get("spark_renew", True):
            continue
        try:
            result["spark"].append(write_spark_renew(title, entry, remaining))
        except Exception as e:
            result["spark"].append({"ok": False, "title": title, "error": repr(e)[:120]})

    # 2) 对象：主动聊天
    if p.get("title"):
        due, reason = partner_due(p)
        if due:
            task = build_partner_task(p, reason)
            result["partner"] = {"ok": True, "task": task["event_id"], "reason": reason}
        else:
            result["partner"] = {"ok": False, "reason": reason}
    return result


def cmd_list() -> None:
    items = []
    for p in sorted(OUTBOX.glob("*.json"), key=lambda x: x.stat().st_mtime):
        d = load(p, {})
        items.append({"id": p.stem, "title": d.get("title"), "kind": d.get("kind"), "reason": d.get("reason"), "created_at": d.get("created_at")})
    print(json.dumps({"count": len(items), "items": items}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tick")
    sub.add_parser("list")
    args = parser.parse_args()
    if args.cmd == "list":
        cmd_list()
    else:
        print(json.dumps(tick(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
