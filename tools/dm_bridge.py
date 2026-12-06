#!/usr/bin/env python
"""抖音私信桥接：只负责“听”和“发”，不生成回复。

- 常驻 Chromium，监听未读单聊，把新消息写入 queue/pending/<message_id>.json
- 监听 queue/replies/<message_id>.json，校验消息未变后发送
- 真正的回复内容由值守 Agent 读取 pending 后写入 replies

用法：python dm_bridge.py run
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from playwright.async_api import async_playwright

from dm_triage import triage_event
from dm_memory import partner as partner_config
from dm_memory import record as memory_record
from dm_memory import record_event as memory_record_event
from dm_autoreply import (
    CHAT_URL,
    COOKIE,
    PROFILE,
    SENSITIVE,
    STATE,
    collect_messages,
    get_items,
    load_json,
    log,
    open_conversation,
    save_json,
    send_message_sequence,
    send_reply,
    wait_ready,
)

QUEUE = STATE / "queue"
PENDING = QUEUE / "pending"
REPLIES = QUEUE / "replies"
DONE = QUEUE / "done"
SENT = QUEUE / "sent"
FAILED = QUEUE / "failed"
STALE = QUEUE / "stale"
ORPHAN = QUEUE / "orphan"
NEEDS_HUMAN = QUEUE / "needs_human"
VIDEO = QUEUE / "video"
VIDEO_DONE = QUEUE / "video-done"

for d in (PENDING, REPLIES, DONE, SENT, FAILED, STALE, ORPHAN, NEEDS_HUMAN, VIDEO, VIDEO_DONE):
    d.mkdir(parents=True, exist_ok=True)

SEEN = STATE / "bridge-seen.json"
REPLIED = STATE / "replied.json"
SENT_COUNT = STATE / "sent.json"
STATUS = STATE / "bridge-status.json"
CONV_STATE = STATE / "conversation-state.json"
SPARK_STATE = STATE / "spark-state.json"

SKIP_TITLE = ["小助手", "客服", "官方", "通知", "系统消息", "创作助手"]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def update_status(**kwargs):
    st = load_json(STATUS, {})
    st.update(kwargs)
    st["updated_at"] = now_iso()
    save_json(STATUS, st)


def mark_sent():
    stamps = [x for x in load_json(SENT_COUNT, {"timestamps": []}).get("timestamps", []) if time.time() - x < 86400]
    stamps.append(time.time())
    save_json(SENT_COUNT, {"timestamps": stamps})


def event_id_for(title: str, message_id: str) -> str:
    return message_id


def _item_time(text: str) -> datetime | None:
    """会话列表时间 → 粗略时间点；只用于估算火花截止，精度够用。"""
    t = (text or "").strip()
    now = datetime.now().astimezone()
    if not t:
        return None
    if t in ("刚刚", "刚才"):
        return now
    m = re.match(r"^(\d+)\s*秒前$", t)
    if m:
        return now - timedelta(seconds=int(m.group(1)))
    m = re.match(r"^(\d+)\s*分钟前$", t)
    if m:
        return now - timedelta(minutes=int(m.group(1)))
    m = re.match(r"^(\d+)\s*小时前$", t)
    if m:
        return now - timedelta(hours=int(m.group(1)))
    m = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if m:
        target = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if target > now:
            target -= timedelta(days=1)
        return target
    m = re.match(r"^昨天\s*(\d{1,2}):(\d{2})$", t)
    if m:
        target = (now - timedelta(days=1)).replace(
            hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0
        )
        return target
    m = re.match(r"^(\d{1,2})/(\d{1,2})$", t)
    if m:
        try:
            target = now.replace(month=int(m.group(1)), day=int(m.group(2)), hour=12, minute=0, second=0, microsecond=0)
            if target > now:
                target = target.replace(year=target.year - 1)
            return target
        except Exception:
            return None
    return None


def _spark_window_hours() -> int:
    try:
        persona = load_json(STATE / "persona.json", {})
        return int((persona.get("spark") or {}).get("window_hours") or 24)
    except Exception:
        return 24


def update_spark_from_item(title: str, streak: dict | None, time_text: str = "") -> dict:
    state = load_json(SPARK_STATE, {})
    entry = state.get(title) or {}
    if streak:
        entry.update(
            {
                "kind": streak.get("kind") or "",
                "count": int(streak.get("count") or 0),
                "label": streak.get("label") or "",
                "active": bool(streak.get("active")),
                "rekindle": bool(streak.get("rekindle")),
                "icon": streak.get("icon") or "",
            }
        )
    else:
        entry.setdefault("active", False)
    entry["last_seen_at"] = now_iso()
    dt = _item_time(time_text)
    if dt:
        entry["last_message_at"] = dt.isoformat(timespec="seconds")
    # 只有确实看到“新消息”时才刷新对方最后来信；这里只在没有记录时兜底
    if dt and not entry.get("last_incoming_at") and not entry.get("last_self_at"):
        entry["last_incoming_at"] = dt.isoformat(timespec="seconds")
    base = entry.get("last_self_at") or entry.get("last_incoming_at") or entry.get("last_message_at")
    if base and entry.get("active"):
        try:
            candidates = [
                datetime.fromisoformat(x)
                for x in (entry.get("last_self_at"), entry.get("last_incoming_at"), entry.get("last_message_at"))
                if x
            ]
            latest = max(candidates) if candidates else datetime.fromisoformat(base)
            entry["deadline_at"] = (latest + timedelta(hours=_spark_window_hours())).isoformat(timespec="seconds")
        except Exception:
            pass
    state[title] = entry
    save_json(SPARK_STATE, state)
    return entry


def relationship_for(title: str, streak: dict | None, has_history: bool) -> str:
    p = partner_config()
    if p.get("title") and title == p.get("title"):
        return "partner"
    if streak and streak.get("active"):
        if streak.get("kind") == "couple":
            return "partner"
        return "known"
    return "known" if has_history else "stranger"


def mark_spark_sent(title: str) -> None:
    state = load_json(SPARK_STATE, {})
    entry = state.get(title) or {}
    stamp = now_iso()
    entry["last_self_at"] = stamp
    entry["last_renew_at"] = stamp
    if entry.get("active"):
        try:
            entry["deadline_at"] = (datetime.fromisoformat(stamp) + timedelta(hours=_spark_window_hours())).isoformat(timespec="seconds")
        except Exception:
            pass
    state[title] = entry
    save_json(SPARK_STATE, state)


def mark_spark_incoming(title: str) -> None:
    state = load_json(SPARK_STATE, {})
    entry = state.get(title) or {}
    entry["last_incoming_at"] = now_iso()
    if not entry.get("last_self_at") and entry.get("active"):
        entry["deadline_at"] = (
            datetime.now().astimezone() + timedelta(hours=_spark_window_hours())
        ).isoformat(timespec="seconds")
    state[title] = entry
    save_json(SPARK_STATE, state)


async def wait_messages(page):
    try:
        await page.wait_for_selector('[data-message-server-id]', timeout=4000)
    except Exception:
        pass
    await asyncio.sleep(0.25)


class Bridge:
    def __init__(self):
        self.page = None
        self.context = None
        self.pw = None
        self.event = asyncio.Event()

    def notify(self):
        self.event.set()

    async def start(self):
        self.pw = await async_playwright().start()
        state = load_json(COOKIE, {})
        self.context = await self.pw.chromium.launch_persistent_context(
            str(PROFILE),
            headless=True,
            ignore_https_errors=True,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            args=["--no-first-run", "--disable-blink-features=AutomationControlled", "--ignore-certificate-errors", "--allow-running-insecure-content"],
        )
        await self.context.add_cookies(state.get("cookies", []))
        for origin in state.get("origins", []):
            items = origin.get("localStorage", [])
            if not items:
                continue
            js = "".join(
                f"try{{localStorage.setItem({json.dumps(x['name'])},{json.dumps(x['value'])})}}catch(e){{}}"
                for x in items
            )
            await self.context.add_init_script(js)
        await self.context.add_init_script(
            """
            (() => {
              if (window.__dmObserverInstalled) return;
              window.__dmObserverInstalled = true;
              let t = null;
              const fire = () => {
                if (t) return;
                t = setTimeout(() => {
                  t = null;
                  try { window.dmNotify && window.dmNotify(); } catch (e) {}
                }, 1200);
              };
              const start = () => new MutationObserver(fire).observe(document.body, {
                childList: true, subtree: true, attributes: true, attributeFilter: ['class']
              });
              if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
              setInterval(fire, 10000);
            })();
            """
        )
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await self.page.expose_function("dmNotify", self.notify)
        await self.page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
        if not await wait_ready(self.page):
            raise RuntimeError("chat_not_ready")
        observer = await self.page.evaluate("() => !!window.__dmObserverInstalled")
        log({"event": "bridge_ready", "observer": observer, "url": self.page.url})
        update_status(running=True, started_at=now_iso(), observer=observer, error=None, last_heartbeat=now_iso())

    async def ensure_page(self):
        if self.page and not self.page.is_closed():
            return
        try:
            if self.context:
                await self.context.close()
        except Exception:
            pass
        await self.start()

    async def scan(self) -> int:
        """按“会话预览是否变化”判断新消息，不再依赖未读红点。

        这样即使消息已被本人点开读过，只要对方又发了新内容，预览变化就会被抓到。
        """
        items = await get_items(self.page)
        seen = load_json(SEEN, {})
        state = load_json(CONV_STATE, {})
        first_run = not state
        queued = 0
        # 管理员会话每 5 分钟强制开一次，不靠未读红点/预览变化，防止漏消息
        self._scan_round = getattr(self, "_scan_round", 0) + 1
        owner_raw = load_json(STATE / "persona.json", {}).get("owner") or ""
        owner = (owner_raw.get("title") if isinstance(owner_raw, dict) else str(owner_raw)).strip()
        force_owner = bool(owner) and self._scan_round % 60 == 0
        for it in items:
            title = it.get("title") or ""
            if it.get("isGroup"):
                continue
            if any(k in title for k in SKIP_TITLE):
                continue
            if re.fullmatch(r"\d{5,}", title):
                continue
            preview = (it.get("preview") or "").strip()
            stamp = it.get("time") or ""
            streak = it.get("streak")
            spark_entry = update_spark_from_item(title, streak, stamp)
            prev = state.get(title) or {}
            changed = preview != (prev.get("preview") or "") or stamp != (prev.get("time") or "")
            is_owner = bool(owner) and title == owner
            if not changed and it.get("unread", 0) <= 0 and not (force_owner and is_owner):
                continue
            if first_run:
                # 首次只建基线，避免把所有会话都打开；历史未回交给 sweep
                state[title] = {
                    "preview": preview,
                    "time": stamp,
                    "streak": streak,
                    "spark": spark_entry,
                    "updated_at": now_iso(),
                }
                continue
            # 会话列表时间不是今天/近几小时的，一律不当新消息处理：
            # 旧会话被补扫翻出来再自动回，是最容易“鬼畜乱回”的来源。
            partner = load_json(STATE / "persona.json", {}).get("partner") or {}
            partner_title = (partner.get("title") if isinstance(partner, dict) else "") or ""
            if not is_owner and title != partner_title and not recent_time(stamp):
                state[title] = {
                    "preview": preview,
                    "time": stamp,
                    "streak": streak,
                    "spark": spark_entry,
                    "updated_at": now_iso(),
                    "note": "old_conversation_ignored",
                }
                continue
            if not await open_conversation(self.page, title):
                continue
            await wait_messages(self.page)
            msgs = await collect_messages(self.page)
            visible = [m for m in msgs if not m.get("system")]
            if not visible:
                continue
            last = visible[-1]
            state[title] = {
                "preview": preview,
                "time": stamp,
                "last_id": last.get("id"),
                "last_from_me": bool(last.get("fromMe")),
                "streak": streak,
                "spark": spark_entry,
                "updated_at": now_iso(),
            }
            if last.get("fromMe"):
                mark_spark_sent(title)
                save_json(CONV_STATE, state)
                continue
            mark_spark_incoming(title)
            mid = last.get("id")
            if not mid or mid in seen or (PENDING / f"{mid}.json").exists():
                save_json(CONV_STATE, state)
                continue

            has_history = any(m.get("fromMe") for m in visible)
            risks = []
            if not has_history:
                risks.append("no_history")
            text = last.get("text") or ""
            item_id = last.get("item_id") or ""
            card_title = last.get("card_title") or ""
            # 视频卡片的 innerText 经常只是作者名；有 item_id 时只信 card_title，
            # 不要把作者名当成视频内容，交给视频简报按 item_id 解析。
            if last.get("type") == "video" and item_id:
                text = card_title
            elif card_title and (not text or len(text) <= 8):
                text = card_title
            if any(k in text for k in SENSITIVE):
                risks.append("sensitive")
            if last.get("type") in ("video", "image", "sticker") and not text:
                risks.append("media")

            event = {
                "event_id": mid,
                "title": title,
                "message_id": mid,
                "is_group": bool(it.get("isGroup")),
                "conversation_time": stamp,
                "text": text,
                "type": last.get("type", "text"),
                "item_id": item_id,
                "needs_video": bool(item_id),
                "card_title": card_title,
                "card_author": last.get("card_author") or "",
                "media_url": (last.get("media") or "") if last.get("type") in ("video", "image", "sticker") else "",
                "context": [
                    {
                        "id": m.get("id"),
                        "fromMe": bool(m.get("fromMe")),
                        "text": (m.get("text") or "")[:300],
                        "type": m.get("type", "text"),
                    }
                    for m in visible[-8:]
                ],
                "risks": risks,
                "detected_at": now_iso(),
                "streak": streak,
                "spark": spark_entry,
                "relationship": relationship_for(title, streak, has_history),
                "avatar": it.get("avatar") or "",
                "online": it.get("online") or "",
            }
            partner = partner_config()
            if partner.get("title") and title == partner.get("title"):
                memory_record_event(event)
            triage = triage_event(event)
            if triage.get("action") == "skip":
                log({"event": "ignored_skip", "title": title, "id": mid, "reason": triage.get("reason"), "text": text[:120]})
                seen[mid] = now_iso()
                save_json(SEEN, seen)
                save_json(CONV_STATE, state)
                continue
            # 同一会话的旧事件作废，只保留最新一条
            for old in list(PENDING.glob("*.json")):
                if old.stem == mid:
                    continue
                old_data = load_json(old, {})
                if old_data.get("title") == title:
                    shutil.move(str(old), str(STALE / old.name))
                    log({"event": "superseded", "title": title, "old_id": old.stem, "new_id": mid})
            save_json(PENDING / f"{mid}.json", event)
            if item_id:
                save_json(VIDEO / f"{mid}.json", event)
            seen[mid] = now_iso()
            queued += 1
            log({"event": "queued", "title": title, "id": mid, "text": text[:120], "risks": risks})

        save_json(CONV_STATE, state)
        if queued:
            # prune seen older than 7 days
            cutoff = time.time() - 7 * 86400
            seen = {k: v for k, v in seen.items() if _ts(v) > cutoff}
            save_json(SEEN, seen)
            update_status(last_queue_at=now_iso(), pending=len(list(PENDING.glob("*.json"))))
        return queued

    async def sweep(self) -> int:
        """补扫：最近单聊里最后一条是对方发的、且没回过的，全部排进待回复。"""
        items = await get_items(self.page)
        seen = load_json(SEEN, {})
        replied = load_json(REPLIED, {})
        pending_titles = set()
        for p in PENDING.glob("*.json"):
            pending_titles.add(load_json(p, {}).get("title") or "")
        queued = 0
        for it in items:
            title = it.get("title") or ""
            stamp = it.get("time") or ""
            if it.get("isGroup") or not title:
                continue
            if any(k in title for k in SKIP_TITLE):
                continue
            if re.fullmatch(r"\d{5,}", title):
                continue
            streak = it.get("streak")
            spark_entry = update_spark_from_item(title, streak, stamp)
            if title in pending_titles:
                continue
            if not recent_time(it.get("time") or ""):
                continue
            if not await open_conversation(self.page, title):
                log({"event": "sweep_open_failed", "title": title})
                continue
            await wait_messages(self.page)
            msgs = await collect_messages(self.page)
            visible = [m for m in msgs if not m.get("system")]
            if not visible:
                continue
            last = visible[-1]
            if last.get("fromMe"):
                continue
            mid = last.get("id")
            if not mid or mid in seen or mid in replied:
                continue
            if (PENDING / f"{mid}.json").exists():
                continue

            has_history = any(m.get("fromMe") for m in visible)
            risks = []
            if not has_history:
                risks.append("no_history")
            text = last.get("text") or ""
            item_id = last.get("item_id") or ""
            card_title = last.get("card_title") or ""
            # 视频卡片的 innerText 经常只是作者名；有 item_id 时只信 card_title，
            # 不要把作者名当成视频内容，交给视频简报按 item_id 解析。
            if last.get("type") == "video" and item_id:
                text = card_title
            elif card_title and (not text or len(text) <= 8):
                text = card_title
            if any(k in text for k in SENSITIVE):
                risks.append("sensitive")
            if last.get("type") in ("video", "image", "sticker") and not text:
                risks.append("media")

            event = {
                "event_id": mid,
                "title": title,
                "message_id": mid,
                "is_group": bool(it.get("isGroup")),
                "conversation_time": stamp,
                "text": text,
                "type": last.get("type", "text"),
                "item_id": item_id,
                "needs_video": bool(item_id),
                "card_title": card_title,
                "card_author": last.get("card_author") or "",
                "media_url": (last.get("media") or "") if last.get("type") in ("video", "image", "sticker") else "",
                "context": [
                    {
                        "id": m.get("id"),
                        "fromMe": bool(m.get("fromMe")),
                        "text": (m.get("text") or "")[:300],
                        "type": m.get("type", "text"),
                    }
                    for m in visible[-8:]
                ],
                "risks": risks,
                "detected_at": now_iso(),
                "swept": True,
                "streak": streak,
                "spark": spark_entry,
                "relationship": relationship_for(title, streak, has_history),
                "avatar": it.get("avatar") or "",
                "online": it.get("online") or "",
            }
            partner = partner_config()
            if partner.get("title") and title == partner.get("title"):
                memory_record_event(event)
            triage = triage_event(event)
            if triage.get("action") == "skip":
                log({"event": "sweep_ignored_skip", "title": title, "id": mid, "reason": triage.get("reason"), "text": text[:120]})
                seen[mid] = now_iso()
                continue
            save_json(PENDING / f"{mid}.json", event)
            if item_id:
                save_json(VIDEO / f"{mid}.json", event)
            seen[mid] = now_iso()
            pending_titles.add(title)
            queued += 1
            log({"event": "sweep_queued", "title": title, "id": mid, "text": text[:120], "risks": risks})
            await asyncio.sleep(0.8)

        if queued:
            save_json(SEEN, seen)
        # 无论有没有补到消息都要刷新，否则看门狗会误判“很久没补扫”而反复触发
        update_status(last_sweep_at=now_iso(), pending=len(list(PENDING.glob("*.json"))))
        log({"event": "sweep_done", "queued": queued})
        return queued

    async def process_replies(self) -> int:
        processed = 0
        for rf in sorted(REPLIES.glob("*.json")):
            data = load_json(rf, {})
            eid = data.get("event_id") or rf.stem
            event_path = PENDING / f"{eid}.json"
            proactive = bool(data.get("proactive")) and not event_path.exists()
            messages = data.get("messages")
            if not messages:
                legacy = (data.get("reply") or "").strip()
                messages = [{"type": "text", "text": legacy}] if legacy else []
            messages = [m for m in messages if m]
            if not messages:
                shutil.move(str(rf), str(FAILED / rf.name))
                continue

            if not event_path.exists() and not proactive:
                shutil.move(str(rf), str(ORPHAN / rf.name))
                continue

            event = load_json(event_path, {}) if event_path.exists() else {}
            title = event.get("title") or data.get("title") or ""
            if not title or not await open_conversation(self.page, title):
                shutil.move(str(rf), str(FAILED / rf.name))
                log({"event": "send_failed", "id": eid, "title": title, "reason": "open_failed"})
                continue

            if not proactive:
                await wait_messages(self.page)
                msgs = await collect_messages(self.page)
                visible = [m for m in msgs if not m.get("system")]
                incoming = [m for m in visible if not m.get("fromMe")]
                if not incoming:
                    shutil.move(str(rf), str(FAILED / rf.name))
                    log({"event": "send_failed", "id": eid, "title": title, "reason": "no_incoming"})
                    continue
                last = incoming[-1]
                if last.get("id") != eid:
                    event["event_id"] = last.get("id")
                    event["message_id"] = last.get("id")
                    event["text"] = last.get("text") or ""
                    event["type"] = last.get("type", "text")
                    event["context"] = [
                        {
                            "id": m.get("id"),
                            "fromMe": bool(m.get("fromMe")),
                            "text": (m.get("text") or "")[:300],
                            "type": m.get("type", "text"),
                        }
                        for m in visible[-8:]
                    ]
                    event["risks"] = list(set(event.get("risks", []) + ["stale"]))
                    save_json(PENDING / f"{last.get('id')}.json", event)
                    if event_path.exists():
                        event_path.unlink()
                    shutil.move(str(rf), str(STALE / rf.name))
                    log({"event": "stale", "old_id": eid, "new_id": last.get("id"), "title": title})
                    continue

            sent = await send_message_sequence(self.page, messages, title)
            summary = " / ".join(
                (m.get("text") or "") if (m.get("type") or "text") == "text" else f"[{(m.get('type') or '')}:{m.get('name') or m.get('index')}]"
                for m in messages
            )
            if sent:
                replied = load_json(REPLIED, {})
                replied[eid] = {
                    "title": title,
                    "reply": summary,
                    "messages": messages,
                    "at": now_iso(),
                    "text": event.get("text", ""),
                    "proactive": proactive,
                }
                save_json(REPLIED, replied)
                mark_sent()
                mark_spark_sent(title)
                partner = partner_config()
                if partner.get("title") and title == partner.get("title"):
                    memory_record(
                        title,
                        [
                            {
                                "id": f"sent-{eid}-{i}",
                                "fromMe": True,
                                "text": (m.get("text") or "") if (m.get("type") or "text") == "text" else "",
                                "type": (m.get("type") or "text"),
                                "at": now_iso(),
                            }
                            for i, m in enumerate(messages)
                        ],
                    )
                if event_path.exists():
                    shutil.move(str(event_path), str(DONE / event_path.name))
                shutil.move(str(rf), str(SENT / rf.name))
                log(
                    {
                        "event": "sent",
                        "id": eid,
                        "title": title,
                        "text": event.get("text", "")[:120],
                        "reply": summary,
                        "messages": len(messages),
                        "proactive": proactive,
                    }
                )
                update_status(last_send_at=now_iso(), pending=len(list(PENDING.glob("*.json"))))
                processed += 1
            else:
                shutil.move(str(rf), str(FAILED / rf.name))
                log(
                    {
                        "event": "send_failed",
                        "id": eid,
                        "title": title,
                        "reason": "verify_failed",
                        "reply": summary,
                        "messages": len(messages),
                        "proactive": proactive,
                    }
                )

            await asyncio.sleep(1.5)
        return processed

    async def run(self):
        await self.start()
        last_scan = 0.0
        last_reload = time.time()
        while True:
            try:
                await self.ensure_page()
                # 页面长跑后 WebSocket/DOM 会僵住：心跳还正常，但新消息不进列表。
                # 空闲时每 5 分钟软刷新一次，避免“进程活着但不回消息”。
                now = time.time()
                if (
                    now - last_reload >= 300
                    and not any(PENDING.glob("*.json"))
                    and not any(REPLIES.glob("*.json"))
                ):
                    try:
                        log({"event": "bridge_reload", "reason": "periodic_refresh"})
                        await self.page.reload(wait_until="domcontentloaded", timeout=60000)
                        await wait_ready(self.page)
                        await asyncio.sleep(2)
                    except Exception as e:
                        log({"event": "bridge_reload_error", "error": repr(e)[:300]})
                    last_reload = time.time()
                if (STATE / "shot.flag").exists():
                    try:
                        await self.page.screenshot(path=str(STATE / "bridge-shot.png"), full_page=False)
                        log({"event": "shot_saved", "url": self.page.url, "items": (await get_items(self.page))[:10]})
                    except Exception as e:
                        log({"event": "shot_error", "error": repr(e)[:300]})
                    finally:
                        (STATE / "shot.flag").unlink(missing_ok=True)
                if (STATE / "sweep.flag").exists():
                    try:
                        await self.sweep()
                    except Exception as e:
                        log({"event": "sweep_error", "error": repr(e)[:300]})
                    finally:
                        (STATE / "sweep.flag").unlink(missing_ok=True)
                now = time.time()
                if now - last_scan >= 5 or self.event.is_set():
                    self.event.clear()
                    await self.scan()
                    last_scan = time.time()
                await self.process_replies()
                update_status(running=True, last_heartbeat=now_iso(), error=None)
            except Exception as e:
                log({"event": "bridge_error", "error": repr(e)[:500]})
                update_status(error=repr(e)[:500])
                try:
                    await self.ensure_page()
                except Exception:
                    pass
                await asyncio.sleep(10)
                continue

            try:
                await asyncio.wait_for(self.event.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass


def recent_time(text: str, max_hours: int = 6) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if t in ("刚刚", "刚才"):
        return True
    if "秒前" in t or "分钟前" in t:
        return True
    m = re.match(r"^(\d+)小时前$", t)
    if m:
        return int(m.group(1)) <= max_hours
    if re.match(r"^\d{1,2}:\d{2}$", t):
        return True
    # 凌晨时列表里的“昨天”可能就是几小时前
    if t.startswith("昨天") and datetime.now().astimezone().hour < 6:
        return True
    return False


def _ts(value: str) -> float:
    try:
        return datetime.fromisoformat(value).timestamp()
    except Exception:
        return 0


def main():
    bridge = Bridge()
    try:
        asyncio.run(bridge.run())
    except KeyboardInterrupt:
        update_status(running=False, stopped_at=now_iso())
        print("stopped")


if __name__ == "__main__":
    main()
