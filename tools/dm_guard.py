#!/usr/bin/env python3
"""云主机抖音桥接守护：只负责保活/重启，不写回复、不调用 dm_reply。"""
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ROOT = Path(ROOT)
STATE = ROOT / "_shared" / "state" / "douyin-dm"
STATUS = STATE / "bridge-status.json"
GUARD = STATE / "guard-status.json"
LOG = STATE / "guard.log"
RUN = ROOT / "tools" / "run_bridge.sh"
SWEEP = STATE / "sweep.flag"
LOGIN_FLAG = STATE / "login_required.flag"
BRIDGE_OUT = STATE / "bridge.out.log"
PENDING_DIR = STATE / "queue" / "pending"
REPLIES_DIR = STATE / "queue" / "replies"
CLEANUP = ROOT / "tools" / "dm_cleanup.py"
CLEANUP_STATUS = STATE / "cleanup-status.json"
PROACTIVE = ROOT / "tools" / "dm_proactive.py"
MEMES = ROOT / "tools" / "dm_memes.py"
MEMES_STATE = STATE / "memes-daily.json"


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg, **kw):
    row = {"ts": now(), "msg": msg, **kw}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def is_zombie(pid):
    try:
        parts = Path(f"/proc/{pid}/stat").read_text().split()
        return len(parts) > 2 and parts[2] == "Z"
    except Exception:
        return True


def bridge_pids():
    out = subprocess.run(["pgrep", "-f", "dm_bridge.py run"], capture_output=True, text=True)
    pids = []
    for token in out.stdout.split():
        if not token.strip().isdigit():
            continue
        pid = int(token)
        if is_zombie(pid):
            continue
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore")
        except Exception:
            continue
        if comm.startswith("python") and "dm_bridge.py" in cmd and "run" in cmd:
            pids.append(pid)
    return pids


def reap():
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
            if pid == 0:
                break
        except ChildProcessError:
            break


def start():
    subprocess.Popen(
        ["bash", str(RUN)],
        cwd=str(RUN.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def stop(pids):
    for pid in pids:
        if is_zombie(pid):
            continue
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    time.sleep(4)
    for pid in pids:
        if is_zombie(pid):
            continue
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
    time.sleep(2)
    reap()


def login_failed():
    try:
        lines = BRIDGE_OUT.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:]
        last_ready = max((i for i, line in enumerate(lines) if '"bridge_ready"' in line), default=-1)
        last_fail = max((i for i, line in enumerate(lines) if "chat_not_ready" in line), default=-1)
        return last_fail > last_ready
    except Exception:
        return False


def heartbeat_age():
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
        ts = datetime.fromisoformat(data["last_heartbeat"])
        return int((datetime.now().astimezone() - ts).total_seconds())
    except Exception:
        return 9999


def pending_count():
    try:
        return len(list(PENDING_DIR.glob("*.json")))
    except Exception:
        return 0


def last_sweep_age():
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
        ts = datetime.fromisoformat(data["last_sweep_at"])
        return int((datetime.now().astimezone() - ts).total_seconds())
    except Exception:
        return 9999


def sweep_running():
    try:
        return SWEEP.exists() and time.time() - SWEEP.stat().st_mtime < 600
    except Exception:
        return False


def write_status(**kw):
    data = {"updated_at": now(), "bridge_pids": bridge_pids(), "heartbeat_age": heartbeat_age(), **kw}
    tmp = GUARD.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(GUARD)


def main():
    actions = []
    last_login_alert = 0.0
    last_cleanup = 0.0
    last_proactive = 0.0
    last_memes = 0.0
    while True:
        reap()
        if time.time() - last_cleanup > 6 * 3600:
            try:
                subprocess.run([sys.executable, str(CLEANUP)], capture_output=True, text=True, timeout=180)
                last_cleanup = time.time()
                try:
                    summary = json.loads(CLEANUP_STATUS.read_text(encoding="utf-8"))
                    log("cleanup_done", freed_bytes=summary.get("freed_bytes", 0), removed=summary.get("removed", {}))
                except Exception:
                    log("cleanup_done")
            except Exception as e:
                log("cleanup_error", error=repr(e)[:200])
        pids = bridge_pids()
        age = heartbeat_age()
        action = ""
        if pids and LOGIN_FLAG.exists():
            LOGIN_FLAG.unlink(missing_ok=True)
        if not pids and login_failed():
            if not LOGIN_FLAG.exists():
                LOGIN_FLAG.write_text(now(), encoding="utf-8")
            action = "login_required"
            if time.time() - last_login_alert > 600:
                last_login_alert = time.time()
                log(action, hint="bridge 停在登录页，需重新扫码/一键登录并更新 cookies")
            write_status(actions=actions[-10:], last_action=action, pending=pending_count(), sweep_age=last_sweep_age(), login_required=True)
            time.sleep(60)
            continue
        if len(pids) == 0:
            action = "start_missing"
            start()
        elif len(pids) > 2:
            action = "restart_duplicate"
            stop(pids)
            start()
        elif age > 120 and not sweep_running():
            action = "restart_stale_heartbeat"
            stop(pids)
            start()
        if action:
            log(action, pids=pids, age=age)
            actions.append({"ts": now(), "action": action, "pids": pids, "age": age})
            actions = actions[-20:]
            time.sleep(12)
        elif pending_count() == 0 and last_sweep_age() > 1800 and not SWEEP.exists():
            SWEEP.touch()
            action = "sweep_triggered"
            log(action, sweep_age=last_sweep_age())
            actions.append({"ts": now(), "action": action, "sweep_age": last_sweep_age()})
            actions = actions[-20:]

        # 每天从 GitHub 更新 dsh-memewiki 梗库，并生成当天要学的 8 条梗
        if time.time() - last_memes > 1800:
            last_memes = time.time()
            try:
                today = datetime.now().astimezone().date().isoformat()
                old_date = ""
                if MEMES_STATE.exists():
                    old_date = json.loads(MEMES_STATE.read_text(encoding="utf-8")).get("date", "")
                if old_date != today and datetime.now().astimezone().hour >= 8:
                    pull = subprocess.run([sys.executable, str(MEMES), "refresh"], capture_output=True, text=True, timeout=300)
                    daily = subprocess.run([sys.executable, str(MEMES), "daily", "--force"], capture_output=True, text=True, timeout=60)
                    log("memes_refreshed", date=today, pull_ok=pull.returncode == 0, daily_ok=daily.returncode == 0)
            except Exception as e:
                log("memes_error", error=repr(e)[:200])

        # 主动消息/火花续命，每 90 秒最多跑一次
        if time.time() - last_proactive > 90:
            last_proactive = time.time()
            try:
                out = subprocess.run([sys.executable, str(PROACTIVE), "tick"], capture_output=True, text=True, timeout=60)
                if out.returncode == 0:
                    result = json.loads(out.stdout or "{}")
                    if result.get("spark") or (result.get("partner") or {}).get("ok"):
                        log("proactive_tick", result=result)
            except Exception as e:
                log("proactive_error", error=repr(e)[:200])

        write_status(actions=actions[-10:], last_action=action or None, pending=pending_count(), sweep_age=last_sweep_age())
        time.sleep(30)


if __name__ == "__main__":
    main()
