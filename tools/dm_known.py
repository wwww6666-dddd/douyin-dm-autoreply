#!/usr/bin/env python
"""管理员手动指定/取消熟人。

名单里的会话即使没有亮火花，也按熟人处理，可自动回；
不在名单、也没有火花计数的，一律先问管理员，不直接回。

用法：
  dm_known.py list
  dm_known.py add "张三" "李四"
  dm_known.py remove "张三"
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dm_persona import PERSONA, load, save

STATE = Path(__file__).resolve().parents[1] / "_shared/state/douyin-dm"


def titles(data: dict) -> list[str]:
    out = []
    for item in data.get("known") or []:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict) and item.get("title"):
            out.append(str(item["title"]).strip())
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for cmd in ("add", "remove"):
        p = sub.add_parser(cmd)
        p.add_argument("titles", nargs="+")
    args = ap.parse_args()

    data = load()
    current = titles(data)

    if args.cmd == "list":
        print(json.dumps({"ok": True, "known": current, "path": str(PERSONA)}, ensure_ascii=False, indent=2))
        return

    if args.cmd == "add":
        for t in args.titles:
            t = t.strip()
            if t and t not in current:
                current.append(t)
    else:
        drop = {t.strip() for t in args.titles if t.strip()}
        current = [t for t in current if t not in drop]

    data["known"] = current
    save(data)
    print(json.dumps({"ok": True, "known": current, "path": str(PERSONA)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
