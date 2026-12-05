#!/usr/bin/env python
"""下载私信里的图片/表情包/视频到本地，供 Agent 查看或抽帧。

用法：
  dm_media.py --url "<media_url>" --id <message_id> [--type image|video|sticker]
输出 JSON：{"ok": true, "path": "..."} 或 {"ok": false, "reason": "..."}
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

OUTDIR = Path(ROOT / "_inbox/douyin/dm")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--type", default="image")
    args = parser.parse_args()

    url = args.url.strip()
    if not url:
        print(json.dumps({"ok": False, "reason": "empty_url"}, ensure_ascii=False))
        return
    if url.startswith("blob:") or url.startswith("data:"):
        print(json.dumps({"ok": False, "reason": "blob_url"}, ensure_ascii=False))
        return

    OUTDIR.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.douyin.com/"})
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "reason": f"download_failed:{exc}"}, ensure_ascii=False))
        return

    ext = ""
    if "video" in ctype or args.type == "video":
        ext = ".mp4"
    elif "png" in ctype:
        ext = ".png"
    elif "webp" in ctype:
        ext = ".webp"
    elif "gif" in ctype:
        ext = ".gif"
    else:
        ext = mimetypes.guess_extension(ctype.split(";")[0]) or ".jpg"
    path = OUTDIR / f"{args.id}{ext}"
    path.write_bytes(data)
    print(json.dumps({"ok": True, "path": str(path), "bytes": len(data), "content_type": ctype}, ensure_ascii=False))


if __name__ == "__main__":
    main()
