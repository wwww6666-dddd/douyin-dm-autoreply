#!/usr/bin/env python
"""定期清理抖音值守产生的图片/表情包/视频/截图/归档队列，避免占存储。

只删“已经处理完且过期”的文件：
- _inbox/douyin/dm：媒体，默认 7 天
- _cache/tmp：临时文件，默认 3 天
- state/*.png：调试截图/登录二维码，默认 1 天
- state/persona-samples.json：人设采样，默认 1 天
- queue/{done,sent,failed,stale,orphan,handled,skipped,cancelled}：归档，默认 14 天
绝对不删 queue/pending、queue/replies、queue/needs_human。
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ROOT = Path(ROOT)
STATE = ROOT / "_shared" / "state" / "douyin-dm"
QUEUE = STATE / "queue"
INBOX = ROOT / "_inbox" / "douyin" / "dm"
TMP = ROOT / "_cache" / "tmp"
STATUS = STATE / "cleanup-status.json"

RETENTION = {
    "media_days": 7,
    "tmp_days": 3,
    "screenshot_days": 1,
    "persona_samples_days": 1,
    "queue_days": 14,
    "log_mb": 20,
    "responder_mb": 5,
}

ARCHIVE_DIRS = ["done", "sent", "failed", "stale", "orphan", "handled", "skipped", "cancelled"]


def prune_files(folder: Path, days: int) -> dict:
    result = {"count": 0, "bytes": 0}
    if not folder.exists():
        return result
    cutoff = time.time() - days * 86400
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
            if stat.st_mtime >= cutoff:
                continue
            size = stat.st_size
            path.unlink()
            result["count"] += 1
            result["bytes"] += size
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return result


def prune_screenshots(days: int) -> dict:
    result = {"count": 0, "bytes": 0}
    cutoff = time.time() - days * 86400
    for path in STATE.glob("*.png"):
        try:
            stat = path.stat()
            if stat.st_mtime >= cutoff:
                continue
            size = stat.st_size
            path.unlink()
            result["count"] += 1
            result["bytes"] += size
        except Exception:
            continue
    return result


def prune_one(path: Path, days: int) -> dict:
    result = {"count": 0, "bytes": 0}
    try:
        if not path.is_file():
            return result
        stat = path.stat()
        if stat.st_mtime >= time.time() - days * 86400:
            return result
        size = stat.st_size
        path.unlink()
        result["count"] = 1
        result["bytes"] = size
    except Exception:
        pass
    return result


def rotate_log(path: Path, max_mb: int) -> dict:
    result = {"rotated": False, "bytes": 0}
    try:
        if not path.exists():
            return result
        size = path.stat().st_size
        if size <= max_mb * 1024 * 1024:
            return result
        backup = path.with_suffix(path.suffix + ".1")
        if backup.exists():
            backup.unlink()
        path.rename(backup)
        result["rotated"] = True
        result["bytes"] = size
    except Exception:
        pass
    return result


def main() -> None:
    removed = {
        "media": prune_files(INBOX, RETENTION["media_days"]),
        "tmp": prune_files(TMP, RETENTION["tmp_days"]),
        "screenshots": prune_screenshots(RETENTION["screenshot_days"]),
        "persona_samples": prune_one(STATE / "persona-samples.json", RETENTION["persona_samples_days"]),
        "queue": {"count": 0, "bytes": 0},
    }
    for name in ARCHIVE_DIRS:
        part = prune_files(QUEUE / name, RETENTION["queue_days"])
        removed["queue"]["count"] += part["count"]
        removed["queue"]["bytes"] += part["bytes"]

    logs = {
        "log": rotate_log(STATE / "log.jsonl", RETENTION["log_mb"]),
        "responder": rotate_log(STATE / "responder.log", RETENTION["responder_mb"]),
    }

    freed = sum(x["bytes"] for x in removed.values() if isinstance(x, dict))
    summary = {
        "ok": True,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "removed": removed,
        "logs": logs,
        "freed_bytes": freed,
        "retention": RETENTION,
    }
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
