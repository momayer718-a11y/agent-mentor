"""macOS per-user service for private indexing and a single scoped Feishu listener."""

import argparse
import fcntl
import json
import os
import plistlib
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import archive
import course
import gateway
import selection
from desktop import require
from setup_feishu import HERE, HOME, cli

LABEL = "local.agent-mentor.classroom"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
DOMAIN = f"gui/{os.getuid()}"
TARGET = DOMAIN + "/" + LABEL
STATUS = HOME / "resident.json"
VERSION = "0.5.0"


def launch(*args, check=True):
    res = subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, timeout=30
    )
    if check and res.returncode:
        raise ValueError("launchctl " + args[0] + " 失败 " + res.stderr.strip()[:240])
    return res


def definition(script, mode, interval, approval):
    env = {
        "HOME": str(Path.home()),
        "MENTOR_HOME": str(HOME),
        "MENTOR_SOURCE_ROOT": str(HERE.parent),
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "PYTHONNOUSERSITE": "1",
    }
    for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "MENTOR_CODEX"):
        if os.getenv(k):
            env[k] = str(Path(os.environ[k]).expanduser().resolve())
    if mode != "off":
        env["MENTOR_LARK_CLI"] = str(Path(cli()).resolve())
    return dict(
        Label=LABEL,
        ProgramArguments=[
            sys.executable,
            "-B",
            str(script),
            "--mode",
            mode,
            "--interval",
            str(interval),
            "--approval",
            approval,
        ],
        RunAtLoad=True,
        KeepAlive=True,
        ProcessType="Background",
        ThrottleInterval=15,
        WorkingDirectory=str(HOME),
        EnvironmentVariables=env,
        Umask=0o077,
        StandardOutPath="/dev/null",
        StandardErrorPath="/dev/null",
    )


def status():
    result = {"installed": PLIST.is_file(), "running": False}
    if sys.platform == "darwin":
        r = launch("print", TARGET, check=False)
        if not r.returncode:
            pid = re.search(r"^\s*pid = (\d+)\s*$", r.stdout, re.M)
            if pid:
                result.update(running=True, pid=int(pid[1]))
    if STATUS.exists():
        st = json.loads(STATUS.read_text())
        age = round(time.time() - st["heartbeat"], 1)
        result["last_heartbeat_seconds"] = age
        if result.get("pid") == st["pid"] and 0 <= age < 45:
            result["live"] = st
    try:
        result["index"] = archive.report()
    except (sqlite3.Error, OSError, ValueError):
        result["index"] = {"status": "not_available"}
    return result


def unload():
    if launch("print", TARGET, check=False).returncode == 0:
        launch("bootout", TARGET)
        for _ in range(60):
            if launch("print", TARGET, check=False).returncode:
                break
            time.sleep(0.15)
        else:
            raise ValueError("后台进程仍在退出")
    STATUS.unlink(missing_ok=True)


def manage(action, mode, interval):
    if action == "status":
        return status()
    require(sys.platform == "darwin", "仅支持 macOS 登录用户服务")
    if action == "stop":
        unload()
        PLIST.unlink(missing_ok=True)
        return status()
    if action == "restart":
        require(PLIST.is_file(), "请先安装服务")
        unload()
        launch("bootstrap", DOMAIN, str(PLIST))
        return status()
    require(
        action == "install" and mode in ("off", "receive", "reply"),
        "请指定 --listen off、receive 或 reply",
    )
    require(10 <= interval <= 86400, "间隔必须在 10 到 86400 秒之间")
    selection.Rules(HOME, archive.policy())
    ver = ""
    if mode != "off":
        c, _, ver = course.approved()
        require(gateway.identity(c) == c["bot"], "机器人身份不匹配")
        gateway.members(c)
    runtime = HOME / "runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    # launchd cannot count on access to Documents after logout or plugin upgrades.
    stage = Path(tempfile.mkdtemp(dir=runtime, prefix=VERSION + "-"))
    for name in (
        "resident",
        "archive",
        "selection",
        "setup_feishu",
        "permissions",
        "gateway",
        "course",
        "knowledge",
        "distill",
        "desktop",
    ):
        shutil.copyfile(HERE / (name + ".py"), stage / (name + ".py"))
    doc = definition(stage / "resident.py", mode, interval, ver)
    data = plistlib.dumps(doc)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    old = PLIST.read_bytes() if PLIST.exists() else None
    unload()
    try:
        with tempfile.NamedTemporaryFile(dir=PLIST.parent, delete=False) as f:
            f.write(data)
        os.replace(f.name, PLIST)
        launch("bootstrap", DOMAIN, str(PLIST))
    except Exception:
        if old:
            PLIST.write_bytes(old)
            launch("bootstrap", DOMAIN, str(PLIST), check=False)
        else:
            PLIST.unlink(missing_ok=True)
        raise
    return status()


def index_loop(stop, interval, notify):
    while not stop.is_set():
        notify(indexer="syncing")
        try:
            stats = archive.sync()
            notify(
                indexer="partial" if stats["failed"] else "waiting",
                index_error=None,
                last_sync=stats["completed"],
            )
        except Exception as exc:
            notify(indexer="error", index_error=type(exc).__name__)
        stop.wait(interval)


def listen_loop(stop, mode, ver, notify):
    delay = 3
    while not stop.is_set():
        begin = time.monotonic()
        notify(listener="checking")
        try:
            gateway.run(mode=mode, expected=ver, notify=notify, stop=stop)
        except gateway.ApprovalChanged:
            notify(listener="awaiting_approval", listener_error="ApprovalChanged")
            # Nothing to reconnect until a teacher has reviewed this binding.
            stop.wait()
            return
        except Exception as exc:
            notify(listener="retrying", listener_error=type(exc).__name__)
        if stop.is_set():
            return
        if time.monotonic() - begin > 120:
            delay = 3
        stop.wait(delay)
        delay = min(300, delay * 2)


def worker(mode, interval, approval):
    os.umask(0o077)
    stop = threading.Event()
    state = dict(
        pid=os.getpid(),
        version=VERSION,
        started=time.time(),
        interval=interval,
        mode=mode,
        listener="disabled" if mode == "off" else "starting",
        indexer="starting",
    )
    guard = threading.Lock()

    def notify(**fields):
        with guard:
            state.update(fields, heartbeat=time.time())
            selection.atomic(STATUS, state)

    def finish(*_):
        stop.set()

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    with (HOME / "resident.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tasks = [
            threading.Thread(
                target=index_loop, args=(stop, interval, notify), daemon=True
            )
        ]
        if mode != "off":
            require(bool(approval), "需要绑定具体课程")
            tasks.append(
                threading.Thread(
                    target=listen_loop, args=(stop, mode, approval, notify), daemon=True
                )
            )
        for t in tasks:
            t.start()
        while not stop.wait(10):
            require(all(t.is_alive() for t in tasks), "工作线程退出")
            notify()
        for t in tasks:
            t.join(2)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=("off", "receive", "reply"), required=True)
    p.add_argument("--approval", required=True)
    p.add_argument("--interval", type=int, required=True)
    a = p.parse_args()
    worker(a.mode, a.interval, a.approval)
