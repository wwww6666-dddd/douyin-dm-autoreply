#!/usr/bin/env python
"""抖音私信值守看门狗。

每 30 秒检查一次：
- 桥接进程是否存活、状态心跳是否新鲜
- 回复队列是否卡住（replies 里超过 120 秒没被消费）
- 待回复是否积压（只告警，不代替 Agent 回复）
- 距上次补扫超过 30 分钟且当前无积压时，写 sweep.flag 触发补扫

异常时自动重启桥接，并把动作写进 log.jsonl。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STATE = Path(ROOT / "_shared/state/douyin-dm")
STATUS = STATE / "bridge-status.json"
BRIDGE_PID = STATE / "bridge.pid"
WATCHDOG_PID = STATE / "watchdog.pid"
WATCHDOG_STATUS = STATE / "watchdog-status.json"
LOG = STATE / "log.jsonl"
PENDING = STATE / "queue" / "pending"
REPLIES = STATE / "queue" / "replies"
SWEEP_FLAG = STATE / "sweep.flag"
SWEEP_LAST = STATE / "sweep.last"
BRIDGE_PS1 = Path(ROOT / "_shared/console/douyin-dm-bridge.ps1")

INTERVAL = int(os.environ.get("DM_WATCHDOG_INTERVAL", "30"))
HEARTBEAT_STALE = 120
REPLY_STUCK = 120
PENDING_ALERT = 180
SWEEP_EVERY = 1800
# venv 的 python.exe 是 launcher + worker，正常就是 2 个进程
EXPECTED_PAIR = 2


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(obj: dict) -> None:
    obj = {"ts": now_iso(), **obj}
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_json(path: Path, default=None):
    try:
        # utf-8-sig 兼容 PowerShell 写出的带 BOM 的 JSON
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default if default is not None else {}


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


CREATE_NO_WINDOW = 0x08000000


def run_hidden(args, timeout: int = 15):
    """静默执行外部命令：不弹命令窗口（否则每 30 秒会闪一个黑框）。"""
    kwargs = {}
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        startupinfo=startupinfo,
        **kwargs,
    )


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        out = run_hidden(["tasklist", "/FI", f"PID eq {pid}", "/NH"], timeout=10).stdout
        return str(pid) in out
    except Exception:
        return False


def proc_counts():
    """进程数由 guard（每分钟）写到 guard-status.json，看门狗只读，不再自己拉 powershell 进程。

    返回 (bridge_procs, watchdog_procs)，超过 5 分钟的旧数据按 -1（未知）处理。
    """
    data = read_json(STATE / "guard-status.json", {})
    if age_seconds(data.get("ts", "")) > 300:
        return -1, -1
    try:
        return int(data.get("bridge_procs", -1)), int(data.get("watchdog_procs", -1))
    except Exception:
        return -1, -1


def sweep_cooldown_ok() -> bool:
    """本地补扫节流：距上次触发不足 SWEEP_EVERY 秒就不再触发，防止补扫风暴。"""
    try:
        last = float(SWEEP_LAST.read_text(encoding="ascii").strip())
    except Exception:
        return True
    return time.time() - last > SWEEP_EVERY


def mark_sweep() -> None:
    try:
        SWEEP_LAST.write_text(f"{time.time():.0f}", encoding="ascii")
    except Exception:
        pass


def bridge_pid() -> int:
    try:
        return int(BRIDGE_PID.read_text(encoding="ascii").strip().splitlines()[0])
    except Exception:
        return 0


def age_seconds(iso_text: str) -> float:
    try:
        return (datetime.now().astimezone() - datetime.fromisoformat(iso_text)).total_seconds()
    except Exception:
        return 10**9


def oldest_age(folder: Path) -> float:
    try:
        files = list(folder.glob("*.json"))
    except Exception:
        return 0.0
    if not files:
        return 0.0
    oldest = min(f.stat().st_mtime for f in files)
    return time.time() - oldest


def restart_bridge(reason: str) -> None:
    log({"event": "watchdog_restart", "reason": reason})
    try:
        run_hidden(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(BRIDGE_PS1),
                "restart",
            ],
            timeout=150,
        )
    except Exception as exc:  # noqa: BLE001
        log({"event": "watchdog_restart_error", "reason": reason, "error": str(exc)})


def main() -> None:
    if WATCHDOG_PID.exists():
        try:
            old = int(WATCHDOG_PID.read_text(encoding="ascii").strip())
        except Exception:
            old = 0
        if old and old != os.getpid() and pid_alive(old):
            print(f"watchdog already running pid={old}")
            return
    WATCHDOG_PID.write_text(str(os.getpid()), encoding="ascii")
    save_json(
        WATCHDOG_STATUS,
        {"running": True, "pid": os.getpid(), "updated_at": now_iso(), "state": "starting"},
    )

    restarts = 0
    last_reason = ""
    last_backlog_log = 0.0
    last_restart_at = 0.0
    pending_alert_since = ""

    while True:
        try:
            status = read_json(STATUS, {})
            bp = bridge_pid()
            alive = pid_alive(bp)
            hb_age = age_seconds(status.get("last_heartbeat") or status.get("updated_at") or "")
            pending_age = oldest_age(PENDING)
            replies_age = oldest_age(REPLIES)
            pending_count = len(list(PENDING.glob("*.json")))
            reply_count = len(list(REPLIES.glob("*.json")))
            bridge_procs, watchdog_procs = proc_counts()

            reason = ""
            if not alive:
                reason = "bridge_pid_dead"
            elif status.get("error"):
                reason = f"bridge_error:{status['error']}"
            elif status.get("running") is False:
                reason = "bridge_not_running"
            elif hb_age > HEARTBEAT_STALE:
                reason = f"heartbeat_stale:{int(hb_age)}s"
            elif reply_count and replies_age > REPLY_STUCK:
                reason = f"replies_stuck:{int(replies_age)}s"
            elif bridge_procs > EXPECTED_PAIR:
                reason = f"bridge_duplicate:{bridge_procs}procs"

            # 重启冷却，避免连续打断
            if reason and time.time() - last_restart_at > 60:
                save_json(
                    WATCHDOG_STATUS,
                    {
                        "running": True,
                        "pid": os.getpid(),
                        "updated_at": now_iso(),
                        "state": "restarting",
                        "reason": reason,
                        "bridge_pid": bp,
                        "pending": pending_count,
                    },
                )
                restart_bridge(reason)
                restarts += 1
                last_reason = reason
                last_restart_at = time.time()
                time.sleep(12)

            # 待回复积压只告警：回复必须由 Agent 现场写，看门狗不代写
            backlog = bool(pending_count and pending_age > PENDING_ALERT)
            if backlog:
                if not pending_alert_since:
                    pending_alert_since = now_iso()
                if time.time() - last_backlog_log > 300:
                    last_backlog_log = time.time()
                    log(
                        {
                            "event": "pending_backlog",
                            "count": pending_count,
                            "oldest_age": int(pending_age),
                            "note": "agent_not_replying",
                        }
                    )
            elif pending_alert_since:
                log({"event": "pending_backlog_cleared", "since": pending_alert_since})
                pending_alert_since = ""

            # 定期补扫“已读未回”：状态和本地标记都要过期才触发，避免补扫风暴打断发送
            last_sweep = status.get("last_sweep_at") or ""
            if pending_count == 0 and reply_count == 0:
                if (not last_sweep or age_seconds(last_sweep) > SWEEP_EVERY) and sweep_cooldown_ok():
                    if not SWEEP_FLAG.exists():
                        SWEEP_FLAG.write_text("auto", encoding="utf-8")
                        mark_sweep()
                        log({"event": "watchdog_sweep_trigger"})

            save_json(
                WATCHDOG_STATUS,
                {
                    "running": True,
                    "pid": os.getpid(),
                    "updated_at": now_iso(),
                    "bridge_pid": bp,
                    "bridge_alive": alive,
                    "heartbeat_age": int(hb_age) if hb_age < 10**8 else None,
                    "pending": pending_count,
                    "pending_oldest_age": int(pending_age),
                    "pending_alert": backlog,
                    "pending_alert_since": pending_alert_since,
                    "replies_waiting": reply_count,
                    "bridge_procs": bridge_procs,
                    "watchdog_procs": watchdog_procs,
                    "restarts": restarts,
                    "last_restart_reason": last_reason,
                },
            )
        except Exception as exc:  # noqa: BLE001
            log({"event": "watchdog_error", "error": str(exc)})

        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
