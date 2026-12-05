#!/usr/bin/env python
"""抖音私信常驻自动回复。

事件驱动：页面 MutationObserver 触发，收到未读单聊后按内容生成短回复并发送。
只处理一对一私聊；群聊、系统通知、敏感内容、媒体贴纸不自动回复。

用法：
  python dm_autoreply.py run            # 常驻
  python dm_autoreply.py once           # 跑一轮
  python dm_autoreply.py once --dry-run # 只打印计划，不发送
  python dm_autoreply.py once --only "昵称"
  python dm_autoreply.py status
  python dm_autoreply.py test-reply "你好"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from playwright.async_api import async_playwright

ROOT = Path(ROOT)
COOKIE = ROOT / "_shared" / "secrets" / "douyin" / "cookies" / "default.json"
CONFIG = ROOT / "_shared" / "secrets" / "douyin" / "dm-config.json"
STATE = ROOT / "_shared" / "state" / "douyin-dm"
REPLIED = STATE / "replied.json"
SENT = STATE / "sent.json"
LOG = STATE / "log.jsonl"
STATUS = STATE / "status.json"
PAUSE = STATE / "paused.flag"

CHAT_URL = "https://www.douyin.com/chat?isPopup=1"
PROFILE = ROOT / "_cache" / "douyin-dm-profile"

DEFAULT_CONFIG = {
    "enabled": True,
    "max_per_cycle": 20,
    "max_per_hour": 10**9,
    "max_per_day": 10**9,
    "min_delay": 3,
    "max_delay": 7,
    "reply_to_media": True,
    "reply_to_stickers": False,
    "active_outgoing_guard_seconds": 90,
    "max_message_age_hours": 24,
    "skip_title_keywords": ["小助手", "客服", "官方", "通知", "系统消息", "创作助手"],
}

SENSITIVE = [
    "借钱", "转账", "银行卡", "身份证", "验证码", "密码", "贷款", "刷单",
    "兼职", "博彩", "赌博", "裸聊", "约炮", "加微信", "微信号", "手机号",
    "地址", "见面", "未成年", "自杀", "抑郁", "吃药", "汇款", "支付宝",
]
SPAM = ["互关", "互粉", "回关", "涨粉", "刷粉", "点赞我", "关注我"]

TEMPLATES = {
    "greeting": ["在的，怎么啦", "嗨，我在", "在呀，你说"],
    "thanks": ["客气啦～", "没事儿", "不客气哈"],
    "compliment": ["哈哈谢谢～", "谢谢支持", "嘿，过奖了"],
    "cooperation": ["可以呀，你说下具体情况", "行，方便发下合作细节吗"],
    "price": ["这个我晚点详细跟你说", "我整理下，稍后回你"],
    "tutorial": ["我整理一下，晚点回你", "这个说来话长，我回头细说"],
    "follow": ["收到，感谢关注～", "谢谢关注哈"],
    "question": ["刚看到，我想一下哈", "这个我得看下，稍后回你"],
    "farewell": ["晚安～", "拜拜，早点休息"],
    "apology": ["没事没事", "没关系～"],
    "share_video": ["看到啦，等会儿刷", "哈哈收到，我看看", "好，晚点看"],
    "share_image": ["收到～", "看到啦"],
    "default": ["嗯嗯，刚看到", "哈哈，刚看到", "收到～"],
}

STATE.mkdir(parents=True, exist_ok=True)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def log(event: dict) -> None:
    event = {"ts": now_iso(), **event}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    print(json.dumps(event, ensure_ascii=False), flush=True)
    _touch_contact(event)


CONTACT = STATE / "contact-state.json"


def _touch_contact(event: dict) -> None:
    """记录每个会话最后一次收发时间，供冷会话判断（日志按天切，这份不切）。"""
    title = (event.get("title") or "").strip()
    kind = event.get("event")
    if not title or kind not in ("queued", "sent"):
        return
    try:
        data = load_json(CONTACT, {})
        rec = data.get(title) or {}
        if rec.get("last_ts"):
            rec["prev_ts"] = rec["last_ts"]
        rec["last_ts"] = event["ts"]
        rec["last_event"] = kind
        rec["last_in" if kind == "queued" else "last_out"] = event["ts"]
        data[title] = rec
        save_json(CONTACT, data)
    except Exception:
        pass


def update_status(**kwargs) -> None:
    st = load_json(STATUS, {})
    st.update(kwargs)
    st["updated_at"] = now_iso()
    save_json(STATUS, st)


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_json(CONFIG, {}))
    return cfg


def clean_text(text: str) -> str:
    text = (text or "").replace("\u200b", "").strip()
    text = re.sub(r"^\d{1,2}:\d{2}\s*", "", text)
    text = re.sub(r"^(昨天|今天|前天|刚刚|\d+分钟前|\d+小时前)\s*", "", text)
    return text.strip()


def choose(category: str, title: str, state: dict) -> str:
    options = TEMPLATES.get(category) or TEMPLATES["default"]
    last = (state.get("last_reply") or {}).get(title)
    pool = [x for x in options if x != last] or options
    return random.choice(pool)


def generate_reply(title: str, msg: dict, state: dict, cfg: dict) -> tuple[str | None, str]:
    text = clean_text(msg.get("text", ""))
    typ = msg.get("type", "text")

    if typ == "sticker":
        if not cfg.get("reply_to_stickers"):
            return None, "sticker_skip"

    is_share = bool(re.search(r"(^分享|来自视频|\[分享|发布了新作品|分享了)", text))
    if typ in ("video", "image") and (not text or is_share):
        if not cfg.get("reply_to_media"):
            return None, "media_skip"
        if typ == "video":
            return choose("share_video", title, state), "video_share"
        return choose("share_image", title, state), "image_share"

    if not text:
        return None, "empty"

    if re.search(r"(微信|加个微|vx|VX|电话|手机号)", text):
        return "先在这里聊吧", "wechat"
    if any(k in text for k in SENSITIVE):
        return None, "sensitive"
    if any(k in text for k in SPAM):
        return None, "spam"

    if re.search(r"(你是谁|你谁|哪位|叫什么)", text):
        return "我呀，你猜～", "who"
    if re.search(r"(是本人吗|真人吗|本人吗)", text):
        return "是呀", "real_person"
    if re.search(r"(多大了|多大|年龄|几岁)", text):
        return "你猜～", "age"
    if re.search(r"(哪里人|哪里的|哪的人|什么地方人)", text):
        return "你猜猜", "location"

    if re.search(r"^(在吗|在不在|你好|您好|hi|hello|嗨|哈喽|早上好|中午好|下午好|晚上好)", text, re.I):
        if "你好" in text or "您好" in text:
            return "你好呀", "greeting"
        return choose("greeting", title, state), "greeting"
    if re.search(r"(谢谢|感谢|多谢|辛苦了)", text):
        return choose("thanks", title, state), "thanks"
    if re.search(r"(晚安|睡了|先睡|拜拜|再见)", text):
        return choose("farewell", title, state), "farewell"
    if re.search(r"(对不起|抱歉|不好意思)", text):
        return choose("apology", title, state), "apology"
    if re.search(r"(羡慕)", text):
        return "哈哈这有啥好羡慕的", "envy"
    if re.search(r"(生日快乐|生日)", text):
        return "谢谢呀～", "birthday"
    if re.search(r"(加油|考试|上课|作业)", text):
        return "加油加油", "encourage"
    if re.search(r"(好看|厉害|优秀|喜欢|支持|牛|棒)", text):
        return choose("compliment", title, state), "compliment"
    if re.search(r"(合作|商务|推广|报价|广告|商单)", text):
        return choose("cooperation", title, state), "cooperation"
    if re.search(r"(多少钱|价格|怎么卖|哪里买|链接|购买)", text):
        return choose("price", title, state), "price"
    if re.search(r"(教程|怎么做|怎么弄|求教|带带|教教|怎么弄)", text):
        return choose("tutorial", title, state), "tutorial"
    if re.search(r"(关注了|已关注|回关|关注你)", text):
        return choose("follow", title, state), "follow"
    if re.search(r"[?？]$|(吗|呢)$", text):
        return choose("question", title, state), "question"
    if re.search(r"^(哈哈|哈哈哈|笑死|6|牛)", text):
        return "哈哈", "laugh"
    return choose("default", title, state), "default"


async def wait_ready(page, timeout: int = 45) -> bool:
    deadline = time.time() + timeout
    clicked = False
    while time.time() < deadline:
        try:
            if await page.locator('[data-e2e="conversation-item"]').count():
                return True
        except Exception:
            pass
        try:
            body = await page.evaluate("document.body.innerText")
        except Exception:
            body = ""
        if "是否保存登录信息" in body and not clicked:
            btn = page.get_by_role("button", name="保存")
            if await btn.count():
                try:
                    await btn.first.click(force=True, timeout=2000)
                    clicked = True
                except Exception:
                    pass
        await asyncio.sleep(1)
    return False


async def get_items(page) -> list[dict]:
    return await page.evaluate(
        """() => Array.from(document.querySelectorAll('[data-e2e="conversation-item"]')).map((el, i) => {
            const t = el.querySelector('.conversationConversationItemtitle');
            const u = el.querySelector('[class*="UnReadCount"]');
            const p = el.querySelector('.ConversationItemHinttextBox');
            const tm = el.querySelector('.ConversationItemTagNextToTitletimeStr');
            const avatar = el.querySelector('img');
            const onlineEl = el.querySelector('.ConversationItemDesconlineStatus');
            const streakEl = el.querySelector('.commonStreakstreakContainer');
            let streak = null;
            if (streakEl) {
                const img = streakEl.querySelector('img.commonStreakicon');
                const src = img ? (img.src || '') : '';
                const labelEl = streakEl.querySelector('.commonStreaknormalText');
                const label = labelEl ? labelEl.innerText.trim() : '';
                const num = (label.match(/\\d+/) || [])[0];
                let kind = 'unknown';
                if (/\\/couple\\//.test(src)) kind = 'couple';
                else if (/\\/mate\\//.test(src)) kind = 'mate';
                else if (/\\/normal\\//.test(src)) kind = 'normal';
                const gray = /gray_/.test(src);
                const rekindle = /重燃中/.test(label);
                streak = {
                    kind,
                    count: num ? parseInt(num, 10) : 0,
                    label,
                    active: !gray && !rekindle,
                    rekindle,
                    icon: src.slice(0, 300)
                };
                if (kind === 'unknown' && !num && !label) streak = null;
            }
            return {
                i,
                title: t ? t.innerText.trim() : '',
                unread: u ? parseInt(u.innerText.trim(), 10) || 0 : 0,
                isGroup: !!el.querySelector('img.commonConversationIconnoDrag'),
                preview: p ? p.innerText.trim().slice(0, 120) : '',
                time: tm ? tm.innerText.trim() : '',
                avatar: avatar ? (avatar.src || '').slice(0, 500) : '',
                online: onlineEl ? onlineEl.innerText.trim() : '',
                streak
            };
        })"""
    )


async def open_conversation(page, title: str) -> bool:
    find_js = """(title) => {
        const items = Array.from(document.querySelectorAll('[data-e2e="conversation-item"]'));
        const item = items.find(x => {
            const t = x.querySelector('.conversationConversationItemtitle');
            return t && t.innerText.trim() === title;
        });
        return item ? item.querySelector('.conversationConversationItemtitle') : null;
    }"""
    # 会话列表是虚拟列表：先把滚动容器拉回顶部，再逐屏向下找
    try:
        await page.evaluate(
            """() => {
                const item = document.querySelector('[data-e2e="conversation-item"]');
                if (!item) return;
                let p = item.parentElement;
                while (p) {
                    const st = getComputedStyle(p);
                    if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && p.scrollHeight > p.clientHeight) {
                        p.scrollTop = 0;
                        return;
                    }
                    p = p.parentElement;
                }
            }"""
        )
        await asyncio.sleep(0.4)
    except Exception:
        pass

    for i in range(8):
        handle = await page.evaluate_handle(find_js, title)
        element = handle.as_element()
        if element:
            try:
                await element.scroll_into_view_if_needed(timeout=3000)
                await element.click(timeout=4000)
                return True
            except Exception:
                return False
        if i < 7:
            try:
                await page.mouse.move(220, 320)
                await page.mouse.wheel(0, 500)
            except Exception:
                pass
            await asyncio.sleep(0.45)
    return False


async def collect_messages(page) -> list[dict]:
    return await page.evaluate(
        """() => {
            const boxes = Array.from(document.querySelectorAll('[data-message-server-id]'));
            return boxes.map(el => {
                const r = el.getBoundingClientRect();
                const c = el.querySelector('[data-e2e="msg-item-content"]');
                const text = (c ? c.innerText : el.innerText || '').trim().replace(/\\n+/g, ' | ');
                const html = c ? c.innerHTML : '';
                let type = 'text';
                if (/BulletBulletVideo|videoContainer/i.test(html)) type = 'video';
                else if (/semi-image|image/i.test(html)) type = 'image';
                else if (/emoji|sticker/i.test(html)) type = 'sticker';
                else if (!text) type = 'unknown';
                let itemId = '', cardTitle = '', cardAuthor = '';
                const fk = Object.keys(el).find(k => k.startsWith('__reactFiber'));
                if (fk) {
                    let f = el[fk], depth = 0;
                    while (f && depth < 12) {
                        const mp = f.memoizedProps || {};
                        const m = mp.message;
                        if (m && m.parsedContent && m.parsedContent.itemId) {
                            const pc = m.parsedContent;
                            itemId = String(pc.itemId);
                            cardTitle = pc.content_title || '';
                            cardAuthor = pc.content_name || '';
                            break;
                        }
                        f = f.return; depth++;
                    }
                }
                if (itemId) type = 'video';
                const v = el.querySelector('video');
                const im = c ? c.querySelector('img') : null;
                let media = '';
                if (v) media = v.currentSrc || v.src || (v.querySelector('source') ? v.querySelector('source').src : '');
                else if (im) media = im.currentSrc || im.src || '';
                return {
                    id: el.getAttribute('data-message-server-id'),
                    y: Math.round(r.y),
                    fromMe: !!el.querySelector('.messageMessageBoxisFromMe'),
                    system: String(el.className).includes('isFullRowCenterMessage'),
                    type,
                    text: text.slice(0, 300),
                    media: (media || '').slice(0, 800),
                    item_id: itemId,
                    card_title: cardTitle.slice(0, 300),
                    card_author: cardAuthor.slice(0, 60)
                };
            }).sort((a, b) => a.y - b.y);
        }"""
    )


async def send_reply(page, reply: str, title: str = "") -> bool:
    editor = page.locator('div[data-slate-editor="true"][contenteditable="true"]').first
    if not await editor.count():
        return False
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")
    await page.keyboard.insert_text(reply)
    await asyncio.sleep(0.8)

    btn = page.locator("svg.e2e-send-msg-btn").first
    if await btn.count():
        await btn.click(force=True)
    else:
        await page.keyboard.press("Enter")

    for _ in range(16):
        await asyncio.sleep(0.4)
        if title:
            try:
                for it in await get_items(page):
                    if it.get("title") == title:
                        preview = (it.get("preview") or "").strip()
                        if preview and (reply[:10] in preview or preview == reply.strip()):
                            return True
                        break
            except Exception:
                pass
        msgs = await collect_messages(page)
        for m in reversed(msgs):
            if m.get("fromMe") and reply[:12] in (m.get("text") or ""):
                return True
        try:
            if not (await editor.inner_text()).strip():
                await asyncio.sleep(0.8)
                if title:
                    for it in await get_items(page):
                        if it.get("title") == title and reply[:10] in (it.get("preview") or ""):
                            return True
                return True
        except Exception:
            pass
    return False


async def open_emoji_panel(page) -> bool:
    """打开输入框旁的表情面板；已经打开则直接返回。"""
    if await page.locator(".componentsemojiim-saas-modal").count():
        return True
    icon = page.locator("svg.messageMsgInputiconAction").first
    if not await icon.count():
        return False
    try:
        await icon.click(force=True)
        await asyncio.sleep(0.8)
    except Exception:
        return False
    return bool(await page.locator(".componentsemojiim-saas-modal").count())


async def select_sticker_tab(page) -> bool:
    """表情面板第 4 个可用 tab 是账号表情包；不是每个版本都有。"""
    tabs = page.locator(".emojiEmojisModalTabsubTab")
    enabled = []
    for i in range(await tabs.count()):
        cls = await tabs.nth(i).get_attribute("class") or ""
        if "disabled" not in cls:
            enabled.append(i)
    if len(enabled) < 4:
        return False
    await tabs.nth(enabled[3]).click(force=True)
    await asyncio.sleep(1.0)
    return True


async def select_quick_emoji_tab(page) -> bool:
    tabs = page.locator(".emojiEmojisModalTabsubTab")
    for i in range(await tabs.count()):
        cls = await tabs.nth(i).get_attribute("class") or ""
        if "disabled" not in cls:
            await tabs.nth(i).click(force=True)
            await asyncio.sleep(0.3)
            return True
    return False


async def _verify_new_from_me(page, before_count: int, before_last_id: str = "", want_type: str = "") -> bool:
    for _ in range(12):
        await asyncio.sleep(0.4)
        msgs = await collect_messages(page)
        from_me = [m for m in msgs if m.get("fromMe")]
        if from_me and (len(msgs) > before_count or (before_last_id and from_me[-1].get("id") != before_last_id)):
            if not want_type or from_me[-1].get("type") in (want_type, "sticker", "image"):
                return True
    return False


async def send_emoji(page, name: str, title: str = "") -> bool:
    """发送账号表情面板里的快捷表情（如“续火花”“比心”）。点击即发送。"""
    if not name:
        return False
    before_msgs = await collect_messages(page)
    before_last = (before_msgs[-1].get("id") if before_msgs else "") or ""
    before = len(before_msgs)
    if not await open_emoji_panel(page):
        return False
    await select_quick_emoji_tab(page)
    item = page.locator(".componentsemojitabPanel .emojiEmojiItememojiItem").filter(has_text=name).first
    if not await item.count():
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return False
    try:
        await item.locator(".emojiEmojiItemimgBox").click(force=True)
    except Exception:
        return False
    return await _verify_new_from_me(page, before, before_last, "sticker")


async def send_sticker(page, index: int, title: str = "") -> bool:
    """发送账号表情包 tab 里第 index 个表情（0 起）。点击即发送。"""
    before_msgs = await collect_messages(page)
    before_last = (before_msgs[-1].get("id") if before_msgs else "") or ""
    before = len(before_msgs)
    if not await open_emoji_panel(page):
        return False
    if not await select_sticker_tab(page):
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return False
    boxes = page.locator(".componentsemojitabPanel .emojiEmojiItemimgBox")
    if await boxes.count() <= index:
        return False
    try:
        await boxes.nth(index).click(force=True)
    except Exception:
        return False
    return await _verify_new_from_me(page, before, before_last, "sticker")


async def send_message_sequence(page, messages: list[dict], title: str = "") -> bool:
    """按顺序发送文字/快捷表情/表情包。任一条失败就停，避免顺序错。"""
    for msg in messages or []:
        typ = (msg.get("type") or "text").lower()
        if typ == "text":
            ok = await send_reply(page, (msg.get("text") or "").strip(), title)
        elif typ == "emoji":
            ok = await send_emoji(page, msg.get("name") or "", title)
        elif typ == "sticker":
            ok = await send_sticker(page, int(msg.get("index") or 0), title)
        else:
            ok = False
        if not ok:
            return False
        await asyncio.sleep(0.7)
    return True


def rate_ok(cfg: dict) -> tuple[bool, str]:
    sent = load_json(SENT, {"timestamps": []})
    stamps = [x for x in sent.get("timestamps", []) if time.time() - x < 86400]
    hour = [x for x in stamps if time.time() - x < 3600]
    if len(hour) >= cfg["max_per_hour"]:
        return False, f"hour_limit({len(hour)})"
    if len(stamps) >= cfg["max_per_day"]:
        return False, f"day_limit({len(stamps)})"
    return True, "ok"


def mark_sent() -> None:
    sent = load_json(SENT, {"timestamps": []})
    stamps = [x for x in sent.get("timestamps", []) if time.time() - x < 86400]
    stamps.append(time.time())
    save_json(SENT, {"timestamps": stamps})


async def process_cycle(page, cfg: dict, dry_run: bool, only: str | None) -> dict:
    items = await get_items(page)
    candidates = []
    for it in items:
        if it["isGroup"]:
            continue
        if it["unread"] <= 0 and not (only and it["title"] == only):
            continue
        if any(k in it["title"] for k in cfg.get("skip_title_keywords", [])):
            continue
        if re.fullmatch(r"\d{5,}", it["title"]):
            continue
        if only and it["title"] != only:
            continue
        candidates.append(it)
    candidates = candidates[: cfg["max_per_cycle"]]

    replied = load_json(REPLIED, {})
    state = load_json(STATE / "engine.json", {"last_reply": {}})
    results = []

    for it in candidates:
        ok, reason = rate_ok(cfg)
        if not ok:
            results.append({"title": it["title"], "status": "rate_limited", "reason": reason})
            break

        if not await open_conversation(page, it["title"]):
            results.append({"title": it["title"], "status": "open_failed"})
            continue
        await asyncio.sleep(2.6)
        msgs = await collect_messages(page)
        incoming = [m for m in msgs if not m.get("fromMe") and not m.get("system")]
        if not incoming:
            results.append({"title": it["title"], "status": "no_incoming"})
            continue
        last = incoming[-1]

        if last["id"] in replied:
            results.append({"title": it["title"], "status": "already_replied", "id": last["id"]})
            continue

        last_ts = (state.get("last_sent_ts") or {}).get(it["title"], 0)
        if time.time() - last_ts < 45:
            results.append({"title": it["title"], "status": "cooldown"})
            continue

        # 最后一条是自己发的：说明已经回过了，不再插话
        visible = [m for m in msgs if not m.get("system")]
        if visible and visible[-1].get("fromMe"):
            results.append({"title": it["title"], "status": "last_is_me"})
            continue

        # 没有任何历史发言：多半是陌生人/消息请求，不自动回
        if not only and not any(m.get("fromMe") for m in visible):
            results.append({"title": it["title"], "status": "no_history_skip"})
            continue

        reply, category = generate_reply(it["title"], last, state, cfg)
        if not reply:
            log({"event": "skip", "title": it["title"], "id": last["id"], "text": last["text"], "type": last["type"], "reason": category})
            results.append({"title": it["title"], "status": "skip", "reason": category, "text": last["text"]})
            continue

        if dry_run:
            results.append({"title": it["title"], "status": "plan", "text": last["text"], "type": last["type"], "reply": reply, "category": category})
            continue

        delay = random.uniform(cfg["min_delay"], cfg["max_delay"])
        await asyncio.sleep(delay)
        sent_ok = await send_reply(page, reply)
        if sent_ok:
            replied[last["id"]] = {"title": it["title"], "reply": reply, "at": now_iso(), "text": last["text"]}
            save_json(REPLIED, replied)
            state.setdefault("last_reply", {})[it["title"]] = reply
            state.setdefault("last_sent_ts", {})[it["title"]] = time.time()
            save_json(STATE / "engine.json", state)
            mark_sent()
            log({"event": "sent", "title": it["title"], "id": last["id"], "text": last["text"], "reply": reply, "category": category})
            results.append({"title": it["title"], "status": "sent", "text": last["text"], "reply": reply})
        else:
            log({"event": "send_failed", "title": it["title"], "id": last["id"], "text": last["text"], "reply": reply})
            results.append({"title": it["title"], "status": "send_failed", "text": last["text"], "reply": reply})

        await asyncio.sleep(2)

    return {"scanned": len(items), "candidates": len(candidates), "results": results}


async def browser_cycle(cfg: dict, dry_run: bool, only: str | None) -> dict:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            ignore_https_errors=True,
            storage_state=str(COOKIE),
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = await context.new_page()
        await page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
        ready = await wait_ready(page)
        if not ready:
            await browser.close()
            return {"error": "chat_not_ready"}
        result = await process_cycle(page, cfg, dry_run, only)
        await browser.close()
        return result


class Watcher:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.event = asyncio.Event()
        self.page = None
        self.browser = None
        self.context = None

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
            args=["--no-first-run", "--disable-blink-features=AutomationControlled"],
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
                }, 1500);
              };
              const start = () => new MutationObserver(fire).observe(document.body, {
                childList: true, subtree: true, attributes: true, attributeFilter: ['class']
              });
              if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
              setInterval(fire, 30000);
            })();
            """
        )
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await self.page.expose_function("dmNotify", self.notify)
        await self.page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=60000)
        if not await wait_ready(self.page):
            raise RuntimeError("chat_not_ready")
        installed = await self.page.evaluate("() => !!window.__dmObserverInstalled")
        log({"event": "watcher_ready", "observer": installed, "url": self.page.url})
        update_status(running=True, started_at=now_iso(), error=None, observer=installed)
        try:
            await self.page.evaluate("() => window.dmNotify && window.dmNotify()")
        except Exception:
            pass

    async def ensure_page(self):
        if self.page and not self.page.is_closed():
            return True
        try:
            if self.context:
                await self.context.close()
            if self.browser:
                await self.browser.close()
        except Exception:
            pass
        await self.start()
        return True

    async def run(self):
        await self.start()
        while True:
            try:
                if PAUSE.exists():
                    await asyncio.sleep(10)
                    continue
                if not self.cfg.get("enabled", True):
                    await asyncio.sleep(10)
                    continue
                await self.ensure_page()
                result = await process_cycle(self.page, self.cfg, False, None)
                if result.get("results"):
                    update_status(last_cycle_at=now_iso(), last_result=result)
                    log({"event": "cycle", **result})
                update_status(running=True, last_heartbeat=now_iso(), error=None)
            except Exception as e:
                log({"event": "error", "error": repr(e)[:500]})
                update_status(error=repr(e)[:500])
                try:
                    await self.ensure_page()
                except Exception:
                    pass
                await asyncio.sleep(15)
                continue

            try:
                await asyncio.wait_for(self.event.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass
            self.event.clear()
            await asyncio.sleep(1.0)


def cmd_status():
    print(json.dumps({
        "status": load_json(STATUS, {}),
        "replied_count": len(load_json(REPLIED, {})),
        "sent_24h": len([x for x in load_json(SENT, {"timestamps": []}).get("timestamps", []) if time.time() - x < 86400]),
        "paused": PAUSE.exists(),
    }, ensure_ascii=False, indent=2))


def cmd_test_reply(text: str):
    state = load_json(STATE / "engine.json", {"last_reply": {}})
    msg = {"type": "text", "text": text}
    reply, category = generate_reply("测试", msg, state, config())
    print(json.dumps({"text": text, "reply": reply, "category": category}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run", "once", "status", "test-reply", "pause", "resume"])
    parser.add_argument("text", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only")
    args = parser.parse_args()

    if args.command == "status":
        cmd_status()
        return
    if args.command == "test-reply":
        if not args.text:
            print("need text")
            return
        cmd_test_reply(args.text)
        return
    if args.command == "pause":
        PAUSE.write_text("paused", encoding="utf-8")
        print("paused")
        return
    if args.command == "resume":
        PAUSE.unlink(missing_ok=True)
        print("resumed")
        return

    cfg = config()
    if args.command == "once":
        result = asyncio.run(browser_cycle(cfg, args.dry_run, args.only))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    watcher = Watcher(cfg)

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        asyncio.run(watcher.run())
    except KeyboardInterrupt:
        update_status(running=False, stopped_at=now_iso())
        print("stopped")


if __name__ == "__main__":
    main()
