#!/usr/bin/env python
"""对象记忆：把她的消息、你的回复和明确说过的偏好存下来。

不调用模型，不做总结；只负责去重、落盘、给值守 Agent 提供上下文。
用法：
  dm_memory.py context --title "<对象昵称>" [--limit 30]
  dm_memory.py remember --title "<对象昵称>" --fact "喜欢吃辣" --kind like
  dm_memory.py show --title "<对象昵称>"
  dm_memory.py partner                 # 看 persona.json 里配置的对象
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STATE = Path(ROOT / "_shared/state/douyin-dm")
MEMORY = STATE / "memory"
PERSONA = STATE / "persona.json"
MAX_RECENT = 300
MAX_FACTS = 120

# 只抓“她明确说自己”的句子，避免把随口一句当永久偏好
FACT_PATTERNS = (
    "我喜欢", "我不喜欢", "我爱", "我讨厌", "我怕", "我想", "我要",
    "我在", "我最近", "我平时", "我习惯", "我生日", "我住", "我一般",
    "我对", "我不能", "我会", "我吃", "我喝", "我看", "我玩",
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def slug(title: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", title).strip("-")[:24] or "chat"
    return safe + "-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]


def path_for(title: str) -> Path:
    MEMORY.mkdir(parents=True, exist_ok=True)
    return MEMORY / f"{slug(title)}.json"


def load(title: str) -> dict:
    path = path_for(title)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data.setdefault("title", title)
            data.setdefault("facts", [])
            data.setdefault("recent", [])
            data.setdefault("candidates", [])
            return data
        except Exception:
            pass
    return {"title": title, "facts": [], "recent": [], "candidates": [], "updated_at": ""}


def save(title: str, data: dict) -> Path:
    data["title"] = title
    data["updated_at"] = now_iso()
    data["recent"] = (data.get("recent") or [])[-MAX_RECENT:]
    data["facts"] = (data.get("facts") or [])[-MAX_FACTS:]
    data["candidates"] = (data.get("candidates") or [])[-MAX_FACTS:]
    path = path_for(title)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _fact_kind(text: str) -> str:
    if any(w in text for w in ("喜欢", "爱", "吃", "喝", "玩", "看")):
        return "like"
    if any(w in text for w in ("不喜欢", "讨厌", "怕", "不能")):
        return "dislike"
    if any(w in text for w in ("生日", "住", "在", "上班", "上学")):
        return "profile"
    return "said"


def _add_fact(data: dict, text: str, kind: str = "", source: str = "chat") -> bool:
    text = _clean(text)[:200]
    if len(text) < 3:
        return False
    for old in data.get("facts") or []:
        if old.get("text") == text and old.get("kind") == (kind or _fact_kind(text)):
            return False
    data.setdefault("facts", []).append(
        {
            "text": text,
            "kind": kind or _fact_kind(text),
            "source": source,
            "at": now_iso(),
        }
    )
    return True


def _extract_candidates(data: dict, msg: dict) -> None:
    text = _clean(msg.get("text") or "")
    if not text or msg.get("fromMe"):
        return
    # 取包含“我……”的短句，最多两句
    pieces = re.split(r"[。！？!?；;\\n]", text)
    for piece in pieces:
        piece = piece.strip()
        if not piece or len(piece) > 80:
            continue
        if not any(p in piece for p in FACT_PATTERNS):
            continue
        if any(x.get("text") == piece for x in data.get("candidates") or []):
            continue
        data.setdefault("candidates", []).append(
            {"text": piece, "message_id": msg.get("id"), "at": msg.get("at") or now_iso()}
        )
        _add_fact(data, piece, "", "auto")


def record(title: str, messages: list[dict]) -> dict:
    """把一批可见消息写入记忆；按 message id 去重。"""
    data = load(title)
    known = {m.get("id") for m in data.get("recent") or [] if m.get("id")}
    added = 0
    for msg in messages:
        mid = msg.get("id")
        text = _clean(msg.get("text") or "")
        typ = msg.get("type") or "text"
        if not mid or mid in known:
            continue
        if not text and typ not in ("sticker", "image", "video"):
            continue
        row = {
            "id": mid,
            "fromMe": bool(msg.get("fromMe")),
            "text": text[:300],
            "type": typ,
            "at": msg.get("at") or now_iso(),
        }
        data.setdefault("recent", []).append(row)
        known.add(mid)
        added += 1
        _extract_candidates(data, row)
        if row["fromMe"]:
            data["last_outgoing_at"] = row["at"]
        else:
            data["last_incoming_at"] = row["at"]
    if added:
        save(title, data)
    return {"ok": True if added else False, "added": added, "path": str(path_for(title))}


def record_event(event: dict) -> dict:
    """从桥接事件里记录对象最近上下文。"""
    title = event.get("title") or ""
    if not title:
        return {"ok": False, "error": "no_title"}
    msgs = []
    for m in event.get("context") or []:
        msgs.append(
            {
                "id": m.get("id") or m.get("message_id") or "",
                "fromMe": bool(m.get("fromMe")),
                "text": m.get("text") or "",
                "type": m.get("type") or "text",
                "at": event.get("detected_at") or now_iso(),
            }
        )
    return record(title, msgs)


def add_fact(title: str, text: str, kind: str = "", source: str = "manual") -> dict:
    data = load(title)
    ok = _add_fact(data, text, kind, source)
    if ok:
        save(title, data)
    return {"ok": ok, "fact": text, "kind": kind or _fact_kind(text), "path": str(path_for(title))}


def context(title: str, limit: int = 30) -> dict:
    data = load(title)
    persona = {}
    try:
        persona = json.loads(PERSONA.read_text(encoding="utf-8"))
    except Exception:
        pass
    partner = (persona.get("partner") or {}).get("title") or (persona.get("partner") or {}).get("name") or ""
    return {
        "title": title,
        "is_partner": bool(partner and title == partner),
        "facts": (data.get("facts") or [])[-20:],
        "candidates": (data.get("candidates") or [])[-10:],
        "recent": (data.get("recent") or [])[-limit:],
        "last_incoming_at": data.get("last_incoming_at"),
        "last_outgoing_at": data.get("last_outgoing_at"),
        "updated_at": data.get("updated_at"),
    }


def partner() -> dict:
    try:
        persona = json.loads(PERSONA.read_text(encoding="utf-8"))
    except Exception:
        persona = {}
    p = persona.get("partner") or {}
    return {
        "title": p.get("title") or p.get("name") or "",
        "aliases": p.get("aliases") or [],
        "enabled": bool(p.get("enabled", True)),
        "proactive": bool(p.get("proactive", True)),
        "spark_renew": bool(p.get("spark_renew", True)),
        "quiet_hours": p.get("quiet_hours") or ["00:30", "08:00"],
        "min_gap_min": int(p.get("min_gap_min") or 180),
        "max_per_day": int(p.get("max_per_day") or 4),
        "spark_warn_min": int(p.get("spark_warn_min") or 60),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("context")
    p.add_argument("--title", required=True)
    p.add_argument("--limit", type=int, default=30)
    sub.add_parser("partner")
    p = sub.add_parser("show")
    p.add_argument("--title", required=True)
    p = sub.add_parser("remember")
    p.add_argument("--title", required=True)
    p.add_argument("--fact", required=True)
    p.add_argument("--kind", default="")
    args = parser.parse_args()

    if args.cmd == "partner":
        print(json.dumps(partner(), ensure_ascii=False, indent=2))
    elif args.cmd == "context":
        print(json.dumps(context(args.title, args.limit), ensure_ascii=False, indent=2))
    elif args.cmd == "show":
        print(json.dumps(load(args.title), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(add_fact(args.title, args.fact, args.kind), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
