#!/usr/bin/env python
"""判断一条私信是否值得回复，只给建议，不发送、不改队列。

规则保守：只把“明显已经收尾”的会话判为 skip，其余给 review 让值守 Agent
结合上下文自己判断；敏感内容一律 needs_human。
有文字的事件会顺手从 dsh-memewiki 全库查 2 条相关梗（meme_hits），只是候选。
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from typing import Any

try:
    from dm_memes import brief_text as _brief_meme
except Exception:
    _brief_meme = None

QUEUE = Path(ROOT / "_shared/state/douyin-dm/queue")
PENDING = QUEUE / "pending"

# 对方只是收尾/道谢，不是在提问或开启新话题
STRONG_ACK = ("谢谢", "谢啦", "感谢", "多谢", "蟹蟹", "thank you", "thanks")
EXACT_ACK = {
    "好的", "好滴", "好嘞", "好", "行", "行吧", "可以", "收到",
    "嗯", "嗯嗯", "哦", "哦哦", "ok", "辛苦了", "麻烦了",
    "没事", "不用了", "知道了", "了解了", "明白了",
}
SOFT_ACK_PREFIX = ("好的", "好滴", "好嘞", "收到", "行吧", "可以")
CLOSING_WORDS = (
    "晚安", "拜拜", "先这样", "回头聊", "下次聊", "不聊了", "睡了", "先忙",
)
REQUEST_WORDS = (
    "吗", "么", "啥", "什么", "怎么", "咋", "哪", "谁", "多少", "几",
    "能不能", "可不可以", "可以吗", "帮", "求", "问一下", "想问", "请问", "问下", "在吗", "在不在",
    "有空", "方便", "发我", "给我", "推荐", "链接", "地址", "电话", "教程", "攻略",
)
QUESTION_RE = re.compile(r"[?？]")

STRANGER_MAX_MIN = 120
STRANGER_HARD_MAX_MIN = 1440
KNOWN_MAX_MIN = 360
VERY_OLD_MIN = 720


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def has_question(text: str) -> bool:
    t = _clean(text)
    if not t:
        return False
    if QUESTION_RE.search(t):
        return True
    return any(w in t for w in REQUEST_WORDS)


def is_ack_only(text: str) -> bool:
    """明显收尾：短句、没有问句/请求，且包含道谢/确认词。"""
    t = _clean(text).lower()
    if not t or len(t) > 24 or has_question(t):
        return False
    if any(t == w.lower() for w in CLOSING_WORDS):
        return True
    if any(w.lower() in t for w in STRONG_ACK):
        return True
    if t in {w.lower() for w in EXACT_ACK}:
        return True
    return any(t.startswith(w) for w in SOFT_ACK_PREFIX)


def is_closing(text: str) -> bool:
    t = _clean(text).lower()
    if not t or len(t) > 16 or has_question(t):
        return False
    return any(w.lower() in t for w in CLOSING_WORDS)


def parse_age_seconds(event: dict[str, Any], now: float | None = None) -> tuple[int | None, str]:
    """优先用会话列表显示的时间；没有就用入队时间。"""
    now = time.time() if now is None else now
    txt = _clean(event.get("conversation_time") or "")
    if txt:
        if txt in ("刚刚", "刚才"):
            return 0, "conversation"
        m = re.match(r"^(\d+)\s*秒前$", txt)
        if m:
            return int(m.group(1)), "conversation"
        m = re.match(r"^(\d+)\s*分钟前$", txt)
        if m:
            return int(m.group(1)) * 60, "conversation"
        m = re.match(r"^(\d+)\s*小时前$", txt)
        if m:
            return int(m.group(1)) * 3600, "conversation"
        if txt == "昨天":
            return 24 * 3600, "conversation"
        if txt == "前天":
            return 48 * 3600, "conversation"
        m = re.match(r"^(\d+)\s*天前$", txt)
        if m:
            return int(m.group(1)) * 86400, "conversation"
        m = re.match(r"^(\d{1,2}):(\d{2})$", txt)
        if m:
            local = datetime.now().astimezone()
            target = local.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
            if target > local:
                target -= timedelta(days=1)
            return max(0, int((local - target).total_seconds())), "conversation"

    stamp = event.get("detected_at") or ""
    try:
        return max(0, int(now - datetime.fromisoformat(stamp).timestamp())), "queued"
    except Exception:
        return None, "unknown"


def _has_history(event: dict[str, Any]) -> bool:
    return any(bool(m.get("fromMe")) for m in (event.get("context") or []))


def _partner_title() -> str:
    try:
        persona = json.loads((QUEUE.parent / "persona.json").read_text(encoding="utf-8"))
        p = persona.get("partner") or {}
        return p.get("title") or p.get("name") or ""
    except Exception:
        return ""


def _owner_titles() -> set[str]:
    """管理员/本人账号；它的话优先听，但仍受隐私和安全红线约束。"""
    titles: set[str] = set()
    try:
        persona = json.loads((QUEUE.parent / "persona.json").read_text(encoding="utf-8"))
        for key in ("owner", "admin"):
            o = persona.get(key) or {}
            if isinstance(o, str):
                titles.add(o)
                continue
            if isinstance(o, dict):
                if o.get("title"):
                    titles.add(str(o["title"]).strip())
                titles.update(str(x).strip() for x in (o.get("aliases") or []) if str(x).strip())
    except Exception:
        pass
    return {x for x in titles if x}


def enrich_event(event: dict[str, Any]) -> dict[str, Any]:
    """给旧事件补上当前火花状态；队列里没有 streak 的老消息也能按熟人判断。"""
    if event.get("streak"):
        return event
    title = event.get("title") or ""
    if not title:
        return event
    try:
        state = json.loads((QUEUE.parent / "spark-state.json").read_text(encoding="utf-8"))
        s = state.get(title) or {}
        if s:
            event["streak"] = {
                "kind": s.get("kind") or "",
                "count": int(s.get("count") or 0),
                "label": s.get("label") or "",
                "active": bool(s.get("active")),
                "rekindle": bool(s.get("rekindle")),
            }
    except Exception:
        pass
    return event


def triage_event(event: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """返回 {action, reason, age_min, has_history, relationship, ...}。

    action:
      reply      明确该回（直接提问/请求/纯表情/续火花）
      review     需要值守 Agent 结合上下文判断，可能回也可能不回
      skip       明显已收尾/旧陌生人闲聊，不建议回
      needs_human 敏感，转人工
    """
    text = _clean(event.get("text") or "")
    typ = (event.get("type") or "text").lower()
    risks = set(event.get("risks") or [])
    event = enrich_event(event)
    age, age_source = parse_age_seconds(event, now)
    age_min = None if age is None else round(age / 60, 1)
    raw_history = _has_history(event)
    is_group = bool(event.get("is_group"))
    ack = is_ack_only(text)
    closing = is_closing(text)
    question = has_question(text)
    partner = _partner_title()
    owner_titles = _owner_titles()
    event_title = _clean(event.get("title") or "")
    is_owner = bool(event_title and event_title in owner_titles)
    streak = event.get("streak") or {}
    streak_active = bool(streak.get("active"))
    streak_kind = streak.get("kind") or ""
    relation = event.get("relationship") or ""
    is_partner = bool(partner and event_title == partner)
    if is_owner:
        relation = "owner"
    elif is_partner:
        relation = "partner"
    elif not relation:
        if streak_active and streak_kind == "couple":
            relation = "partner"
        elif streak_active:
            relation = "known"
        elif raw_history:
            relation = "known"
        else:
            relation = "stranger"

    # 有火花的好友按熟人处理，不因为“最近 8 条没有我”被误判陌生人
    has_history = raw_history or streak_active or relation in ("known", "partner", "owner")
    intimacy = {
        "relationship": relation,
        "is_owner": is_owner,
        "streak_active": streak_active,
        "streak_kind": streak_kind,
        "streak_days": int(streak.get("count") or 0),
        "streak_label": streak.get("label") or "",
        "rekindle": bool(streak.get("rekindle")),
    }
    meme_hits: list[dict[str, Any]] = []
    if text and _brief_meme:
        try:
            ctx_texts = [str(m.get("text") or "") for m in (event.get("context") or [])[-6:]]
            meme_hits = _brief_meme(text, context=ctx_texts, limit=2)
        except Exception:
            meme_hits = []

    base = {
        "action": "review",
        "reason": "",
        "age_min": age_min,
        "age_source": age_source,
        "has_history": has_history,
        "is_group": is_group,
        "ack_only": ack,
        "question": question,
        "text": text[:120],
        "type": typ,
        "relationship": relation,
        "is_owner": is_owner,
        "is_partner": is_partner,
        "streak": streak,
        "intimacy": intimacy,
        # 对象、所有熟人（有/无亮火花）和管理员允许自动落回复；陌生人默认拦。
        "auto_reply_allowed": bool(is_owner or is_partner or relation in ("known", "partner", "owner")),
        "meme_hits": meme_hits,
    }

    if is_group:
        base.update(action="skip", reason="群聊不回复")
        return base
    if "sensitive" in risks:
        base.update(action="needs_human", reason="含敏感内容，需本人确认")
        return base
    # 管理员/本人：优先读指令并执行，不要当普通陌生人。
    if is_owner:
        base.update(action="review", reason="管理员/本人消息，优先按指令处理（仍守隐私/安全红线）")
        return base
    # 旧陌生人隔一天就不追，纯表情也不追；熟人/火花好友不受影响。
    if not has_history and age is not None and age >= STRANGER_HARD_MAX_MIN * 60:
        base.update(action="skip", reason=f"陌生人消息已隔 {age_min} 分钟，默认不回")
        return base
    if typ == "sticker" and (not text or text.strip() in ("[表情]", "[动画表情]", "表情")):
        if not base["auto_reply_allowed"]:
            base.update(action="review", reason="纯表情，但不是对象/亮火花好友，先判断要不要接")
        else:
            base.update(action="reply", reason="纯表情也要接住，回一个表情/短句")
        return base
    if "火花" in text or intimacy["rekindle"]:
        base.update(action="reply", reason="火花/续火花消息，优先接住")
        return base
    if ack or closing:
        if relation == "partner":
            base.update(action="review", reason="对象收尾，可回可不说；别硬聊")
        else:
            base.update(action="skip", reason="对方已收尾（感谢/好的/收到/晚安），不需要再回")
        return base
    if typ == "image" and not text:
        base.update(action="review", reason="图片消息，先看内容再判断要不要回")
        return base
    if typ == "video" and not text:
        base.update(action="review", reason="视频消息，先看内容再判断要不要回")
        return base
    if not text and typ == "text":
        base.update(action="review", reason="无文字，需看上下文判断")
        return base
    if not has_history:
        # 陌生人隔了一天以上，默认视为旧会话结束；哪怕最后一句是“在吗”也不追。
        if age is not None and age >= STRANGER_HARD_MAX_MIN * 60:
            base.update(action="skip", reason=f"陌生人消息已隔 {age_min} 分钟，默认不回")
            return base
        if age is not None and age > STRANGER_MAX_MIN * 60 and not question:
            base.update(action="skip", reason=f"陌生人消息已过 {age_min} 分钟且不是提问/请求")
            return base
        if question:
            base.update(action="review", reason="陌生人提问，判断是否值得回（旧消息可不回）")
            return base
        base.update(action="review", reason="陌生人无历史，结合上下文判断")
        return base
    if question:
        base.update(action="reply", reason="对方在直接提问/请求")
        return base
    if age is not None and age > VERY_OLD_MIN * 60:
        base.update(action="review", reason=f"对话已隔 {age_min} 分钟，判断是否已经结束")
        return base
    if age is not None and age > KNOWN_MAX_MIN * 60:
        base.update(action="review", reason=f"对话已隔 {age_min} 分钟，判断还值不值得接")
        return base
    base.update(action="review", reason="普通陈述，判断是否接话")
    return base


def load_event(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", help="事件文件路径或 message_id；不传则汇总 pending")
    args = parser.parse_args()

    if args.event:
        path = Path(args.event)
        if not path.exists():
            path = PENDING / f"{args.event}.json"
        event = load_event(path)
        print(json.dumps(triage_event(event), ensure_ascii=False, indent=2))
        return

    counts = {"reply": 0, "review": 0, "skip": 0, "needs_human": 0}
    items = []
    for path in sorted(PENDING.glob("*.json"), key=lambda p: p.stat().st_mtime):
        result = triage_event(load_event(path))
        counts[result["action"]] = counts.get(result["action"], 0) + 1
        items.append({"id": path.stem, "title": load_event(path).get("title"), **result})
    print(json.dumps({"counts": counts, "items": items}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
