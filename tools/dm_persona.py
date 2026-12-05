#!/usr/bin/env python
"""查看 / 设置抖音私信回复人设。

用法：
  dm_persona.py init                      # 没有就写默认人设
  dm_persona.py show                      # 看当前 JSON
  dm_persona.py render                    # 看给 Agent 读的 Markdown
  dm_persona.py set --age 21 --tone "短句口语" --catchphrases "咋啦,行,好家伙"
  dm_persona.py set --examples "在吗=>在，说;谢谢=>客气啥"
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STATE = Path(ROOT / "_shared/state/douyin-dm")
PERSONA = STATE / "persona.json"

DEFAULT = {
    "version": 1,
    "name": "",
    "nickname": "",
    "age": None,
    "gender": "",
    "city": "",
    "identity": "",
    "tone": "短句、口语、像随手回微信；1 句为主，最多 2 句，尽量 20 字以内",
    "relationship_style": "对象的会话可以叫宝宝；熟人/朋友可以贫嘴、互损、接梗，但不叫宝宝；半熟自然；陌生人不热络",
    "humor": "有幽默感、有梗，懂 dsh-memewiki 里的网络梗和黑色幽默；不油、不失风度；不适合的场合不开玩笑",
    "temperament": "很少生气，情绪稳定；被冒犯也先稳住",
    "address": "叫名字/外号/你；对象叫宝宝；不叫熟人宝宝",
    "style_notes": "不要把这些词当口头禅：哈哈、好家伙、收到；宝宝只叫对象，不叫熟人；偶尔自然出现可以，不要每条都带",
    "emoji": "少量；可以发快捷表情和账号表情包，但别每句都带",
    "multi_message": {
        "enabled": True,
        "max": 4,
        "note": "不限制只能发一条；可以拆成 1-3 条短消息，别刷屏",
    },
    "stickers": {"enabled": True, "note": "账号表情包按编号发；纯表情消息可以回表情"},
    "memes": {"daily": True, "source": "GitHub thawline/dsh-memewiki", "total": 6792, "note": "dsh-memewiki 全库可查（8 条只是每天热身），聊天时按上下文自然用，不硬凹"},
    "spark": {"warn_min": 60, "renew_all": True, "window_hours": 24, "note": "火花离断还剩一小时，自动发“续火花”"},
    "admin": {
        "enabled": False,
        "title": "",
        "aliases": [],
        "note": "可选管理员；拿不准回不回/怎么回时发给他决定，权限等同本人",
    },
    "owner": {
        "title": "",
        "aliases": [],
        "role": "admin",
        "enabled": False,
        "note": "兼容旧字段；等同 admin，建议用 admin",
    },
    "partner": {
        "title": "",
        "aliases": ["宝宝"],
        "enabled": False,
        "proactive": False,
        "spark_renew": True,
        "quiet_hours": ["00:30", "08:00"],
        "min_gap_min": 180,
        "max_per_day": 4,
    },
    "known": [],
    "catchphrases": ["咋啦", "行啊", "哦哦", "确实"],
    "avoid": ["亲", "您好", "感谢您的留言", "很高兴为您服务", "收到", "看到啦", "刚在忙", "本人回的", "回得慢"],
    "taboos": [
        "不借钱、不转账",
        "不给身份证/银行卡/验证码/密码/住址/手机号",
        "不承诺价格、合同、见面时间、投资回报、感情承诺",
        "不编事实",
    ],
    "privacy": "不主动自报全名、学校、具体住址、手机号；被问城市就说“郑州这边”，不报街道/小区",
    "examples": [
        {"them": "在吗", "me": "在，说"},
        {"them": "谢谢", "me": "客气啥"},
        {"them": "真是本人吗", "me": "是我，如假包换"},
        {"them": "分享一个猫视频", "me": "这猫也太胖了"},
        {"them": "这个多少钱", "me": "我看看哈，晚点给你准信"},
    ],
    "updated_at": "",
}


def load() -> dict:
    if not PERSONA.exists():
        return dict(DEFAULT)
    try:
        data = json.loads(PERSONA.read_text(encoding="utf-8"))
        return {**DEFAULT, **data}
    except Exception:
        return dict(DEFAULT)


def save(data: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    tmp = PERSONA.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PERSONA)


def split_list(value: str) -> list[str]:
    return [x.strip() for x in value.replace("|", ",").split(",") if x.strip()]


def parse_examples(value: str) -> list[dict]:
    out = []
    for part in value.replace("；", ";").split(";"):
        if "=>" not in part:
            continue
        them, me = part.split("=>", 1)
        if them.strip() and me.strip():
            out.append({"them": them.strip(), "me": me.strip()})
    return out


def render(data: dict) -> str:
    lines = [
        "# 当前回复人设",
        f"- 名字：{data.get('name', '')}（内部标识，不主动自报）",
        f"- 昵称/外号：{data.get('nickname', '')}",
        f"- 年龄/性别：{data.get('age', '')} 岁 / {data.get('gender', '')}",
        f"- 城市：{data.get('city', '')}",
        f"- 身份：{data.get('identity', '')}",
        f"- 语气：{data.get('tone', '')}",
        f"- 关系分寸：{data.get('relationship_style', '')}",
        f"- 幽默感：{data.get('humor', '')}",
        f"- 脾气：{data.get('temperament', '')}",
        f"- 称呼：{data.get('address', '')}",
        f"- 口头禅注意：{data.get('style_notes', '')}",
        f"- 表情：{data.get('emoji', '')}",
        f"- 多条消息：{(data.get('multi_message') or {}).get('note', '')}",
        f"- 表情包：{(data.get('stickers') or {}).get('note', '')}",
        f"- 梗库：{(data.get('memes') or {}).get('note', '')}",
        f"- 火花：{(data.get('spark') or {}).get('note', '')}",
        *([f"- 对象：{(data.get('partner') or {}).get('title')}（主动聊天：{(data.get('partner') or {}).get('proactive', False)}；安静时段：{(data.get('partner') or {}).get('quiet_hours')}）"] if (data.get('partner') or {}).get('title') else []),
        *([f"- 管理员/本人：{((data.get('admin') or {}).get('title') or (data.get('owner') or {}).get('title'))}（{((data.get('admin') or {}).get('note') or (data.get('owner') or {}).get('note') or '')}）"] if ((data.get('admin') or {}).get('title') or (data.get('owner') or {}).get('title')) else []),
        *([f"- 手动熟人：{'、'.join(str(x.get('title') if isinstance(x, dict) else x) for x in data.get('known', []))}（这些人即使没火花也按熟人，可自动回）"] if data.get("known") else []),
        f"- 常用口头禅：{'、'.join(data.get('catchphrases', []))}",
        f"- 避免用词：{'、'.join(data.get('avoid', []))}",
        f"- 隐私：{data.get('privacy', '')}",
        "- 红线：",
    ]
    lines += [f"  - {x}" for x in data.get("taboos", [])]
    lines.append("- 示例：")
    for ex in data.get("examples", []):
        lines.append(f"  - 对方：{ex.get('them')} → 回：{ex.get('me')}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("show")
    sub.add_parser("render")

    p = sub.add_parser("set")
    for key in ["name", "nickname", "gender", "city", "identity", "tone", "relationship-style", "humor", "temperament", "address", "style-notes", "emoji", "privacy"]:
        p.add_argument("--" + key, dest=key.replace("-", "_"))
    p.add_argument("--age", type=int)
    p.add_argument("--catchphrases")
    p.add_argument("--avoid")
    p.add_argument("--taboos")
    p.add_argument("--examples")

    args = parser.parse_args()

    if args.cmd == "init":
        data = load()
        save(data)
        print(json.dumps({"ok": True, "path": str(PERSONA), "persona": data}, ensure_ascii=False, indent=2))
        return

    if args.cmd == "show":
        print(json.dumps(load(), ensure_ascii=False, indent=2))
        return

    if args.cmd == "render":
        print(render(load()))
        return

    data = load()
    for key in ["name", "nickname", "gender", "city", "identity", "tone", "relationship_style", "humor", "temperament", "address", "style_notes", "emoji", "privacy"]:
        value = getattr(args, key, None)
        if value is not None:
            data[key] = value
    if args.age is not None:
        data["age"] = args.age
    if args.catchphrases is not None:
        data["catchphrases"] = split_list(args.catchphrases)
    if args.avoid is not None:
        data["avoid"] = split_list(args.avoid)
    if args.taboos is not None:
        data["taboos"] = split_list(args.taboos)
    if args.examples is not None:
        data["examples"] = parse_examples(args.examples)
    save(data)
    print(json.dumps({"ok": True, "path": str(PERSONA), "persona": data}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
