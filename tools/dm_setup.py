#!/usr/bin/env python
"""一条命令完成抖音私信值守的初始配置（可重复执行，不会覆盖已有值）。

用法：
  dm_setup.py --interactive
  dm_setup.py --name "小王" --city "郑州" --admin-title "老王" --yes
  dm_setup.py --no-admin --yes

做的事：
  1. 建好 queue / state / secrets 目录
  2. 写 persona.json（已有则只补缺失字段）
  3. 可选设置管理员（admin）或明确不设
  4. 打印下一步：登录 → 启动 guard → 拉起值守 agent
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dm_persona import DEFAULT, PERSONA, STATE, load, save

ROOT = Path(__file__).resolve().parents[1]
QUEUE = STATE / "queue"
SECRETS = ROOT / "_shared" / "secrets" / "douyin" / "cookies"
DIRS = [
    QUEUE / name
    for name in (
        "pending", "replies", "done", "sent", "failed", "stale", "orphan",
        "needs_human", "skipped", "outbox", "video", "video-done", "admin_ask",
    )
]


def ensure_dirs() -> None:
    for d in DIRS:
        d.mkdir(parents=True, exist_ok=True)
    SECRETS.mkdir(parents=True, exist_ok=True)


def ask(prompt: str, default: str = "") -> str:
    tip = f"（默认 {default}）" if default else ""
    try:
        value = input(f"{prompt}{tip}：").strip()
    except EOFError:
        return default
    return value or default


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--interactive", action="store_true")
    ap.add_argument("--name")
    ap.add_argument("--nickname")
    ap.add_argument("--city")
    ap.add_argument("--identity")
    ap.add_argument("--tone")
    ap.add_argument("--admin-title", default=None, help="管理员昵称；传空字符串表示不设")
    ap.add_argument("--admin-aliases", default="")
    ap.add_argument("--no-admin", action="store_true")
    ap.add_argument("--partner-title", default=None)
    ap.add_argument("--no-partner", action="store_true")
    ap.add_argument("--yes", action="store_true", help="不询问，直接按参数/默认写")
    args = ap.parse_args()

    data = load()
    # 兼容旧配置：只有 owner 没有 admin 时，把 owner 当作管理员
    if not (data.get("admin") or {}).get("title") and (data.get("owner") or {}).get("title"):
        owner = data.get("owner") or {}
        data["admin"] = {
            "enabled": True,
            "title": owner.get("title") or "",
            "aliases": owner.get("aliases") or [],
            "note": "管理员；拿不准回不回/怎么回时发给他决定，权限等同本人",
        }
    if args.interactive and not args.yes:
        print("== 抖音私信值守初始化（直接回车用默认/跳过）==")
        data["name"] = ask("账号主人怎么称呼（内部用，不会自报）", data.get("name") or "")
        data["nickname"] = ask("昵称/外号", data.get("nickname") or "")
        data["city"] = ask("所在城市（可留空）", data.get("city") or "")
        data["identity"] = ask("身份/职业（可留空）", data.get("identity") or "")
        data["tone"] = ask("说话语气（短句口语/话多点/正式一点）", data.get("tone") or DEFAULT["tone"])
        admin_title = ask("有没有一个可以帮你拿主意的管理员？填他的抖音昵称，没有就留空", "")
        if admin_title:
            args.admin_title = admin_title
        else:
            args.no_admin = True
        partner = ask("有没有对象要主动聊天？填昵称，没有就留空", (data.get("partner") or {}).get("title") or "")
        if partner:
            args.partner_title = partner

    for key, value in (
        ("name", args.name), ("nickname", args.nickname), ("city", args.city),
        ("identity", args.identity), ("tone", args.tone),
    ):
        if value is not None:
            data[key] = value

    if args.no_admin:
        data["admin"] = {**(data.get("admin") or {}), "enabled": False, "title": ""}
        data["owner"] = {**(data.get("owner") or {}), "enabled": False, "title": ""}
    elif args.admin_title is not None:
        title = args.admin_title.strip()
        aliases = [x.strip() for x in args.admin_aliases.replace("|", ",").split(",") if x.strip()]
        data["admin"] = {
            "enabled": bool(title),
            "title": title,
            "aliases": aliases,
            "note": "管理员；拿不准回不回/怎么回时发给他决定，权限等同本人",
        }
        if title:
            data["owner"] = {**(data.get("owner") or {}), "enabled": True, "title": title, "aliases": aliases}

    if args.no_partner:
        data["partner"] = {**(data.get("partner") or {}), "enabled": False, "proactive": False, "title": ""}
    elif args.partner_title is not None:
        data["partner"] = {
            **(data.get("partner") or {}),
            "enabled": bool(args.partner_title.strip()),
            "proactive": bool(args.partner_title.strip()),
            "title": args.partner_title.strip(),
        }

    ensure_dirs()
    save(data)

    admin = data.get("admin") or {}
    print(json.dumps({
        "ok": True,
        "root": str(ROOT),
        "persona": str(PERSONA),
        "admin": {"enabled": bool(admin.get("enabled") and admin.get("title")), "title": admin.get("title") or ""},
        "partner": (data.get("partner") or {}).get("title") or "",
        "dirs_ready": len(DIRS),
        "next": [
            "1) 登录抖音，导出 storage_state 到 _shared/secrets/douyin/cookies/default.json（必须带 origins）",
            "2) cd tools && ./run_bridge.sh，确认 bridge-status.json 的 observer=true",
            "3) 启动 guard：.venv/bin/python dm_guard.py",
            "4) 拉起唯一的值守 agent，按 VM_TASK.md 循环",
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
