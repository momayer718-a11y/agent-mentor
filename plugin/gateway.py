"""Scoped Feishu event subscription, one delivery per message and receipts."""

import fcntl
import json
import queue
import re
import sqlite3
import subprocess
import threading
import time

import course
import desktop
from desktop import require
from setup_feishu import CONFIG, EVENT, HOME, PROFILE, call, cli, profile_id


class ApprovalChanged(ValueError):
    """The application, audience, or approved course needs review."""


def identity(c):
    app = json.loads(CONFIG.read_text())["app_id"]
    if app != profile_id() or app != c["app"]:
        raise ApprovalChanged("飞书应用不匹配")
    return call("api", "GET", "/open-apis/bot/v3/info", "--as", "bot")["data"][
        "open_id"
    ]


def members(c):
    m = call(
        "im", "+chat-members-list", "--chat-id", c["chat"], "--as", "bot", "--page-all"
    )["data"]
    require(
        m.get("chat_id") == c["chat"]
        and not m.get("has_more")
        and not m.get("truncations"),
        "无法核验完整群成员",
    )
    if {x["member_id"] for x in m["users"]} != set(c["users"]) or [
        b["app_id"] for b in m["bots"]
    ] != [c["app"]]:
        raise ApprovalChanged("接收群成员已变化")


def question(c, bot, e):
    if not (
        e.get("type") == EVENT
        and e.get("chat_type") == "group"
        and e.get("chat_id") == c["chat"]
        and e.get("sender_type") == "user"
        and e.get("sender_id") in c["users"]
        and e.get("message_type") in ("text", "post")
        and re.fullmatch("om_[a-zA-Z0-9_-]+", e.get("message_id", ""))
    ):
        return None
    mentions = e.get("mentions") or []
    if not bot or not any(m.get("id") == bot for m in mentions):
        return None
    text = e.get("content", "")
    for m in mentions:
        if m.get("key"):
            text = text.replace(m["key"], "")
        if m.get("name"):
            text = text.replace("@" + m["name"], "")
    text = re.sub(r"<at\b[^>]*>.*?</at>", "", text).strip()
    return text if 0 < len(text) <= 800 and course.clean(text) else None


def ledger():
    HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    db = sqlite3.connect(HOME / "deliveries.sqlite", isolation_level=None)
    db.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, status TEXT, version TEXT, created REAL,
        query TEXT, answer TEXT, audit TEXT, reply TEXT)""")
    db.execute("PRAGMA secure_delete=ON")
    expire(db)
    return db


def expire(db):
    db.execute(
        "update jobs set status='expired',query=NULL,answer=NULL where created<? and status in ('queued','prepared','running')",
        (time.time() - 86400,),
    )
    db.execute(
        "update jobs set answer=NULL where created<? and status='sending'",
        (time.time() - 86400,),
    )


def reply_args(mid, answer):
    return [
        "im",
        "+messages-reply",
        "--as",
        "bot",
        "--message-id",
        mid,
        "--text",
        answer,
        "--idempotency-key",
        course.digest(mid)[:40],
        "--json",
    ]


def answer_for(c, docs, query):
    local = course.local_answer(query, docs)
    if local:
        text, refs = local
        audit = dict(route="local")
    else:
        evidence = course.retrieve(query, docs)
        if evidence:
            result, audit = desktop.teach(c["project"], c["model"], query, evidence)
        else:
            result, audit = {"answer": "", "refs": []}, dict(route="unmatched")
        text, refs = course.render(result, evidence), result["refs"]
    require(course.clean(text) and len(text) <= 4200, "回答未通过外发检查")
    audit.update(
        refs=refs,
        sources=[docs[i - 1]["kind"] for i in refs],
        lessons=[docs[i - 1]["code"] for i in refs if docs[i - 1].get("code")],
    )
    return text, audit


def rehearsal(query):
    """Simulate only the message. Never write a live delivery receipt."""
    c, docs, ver = course.approved()
    require(identity(c) == c["bot"], "应用标识不一致")
    members(c)
    mid = "om_" + "0" * 32
    event = dict(
        type=EVENT,
        chat_type="group",
        sender_type="user",
        message_type="text",
        chat_id=c["chat"],
        sender_id=c["users"][0],
        message_id=mid,
        mentions=[dict(id=c["bot"], key="@_user_1")],
        content="@_user_1 " + query,
    )
    q = question(c, c["bot"], event)
    require(q, "问题格式无效")
    text, receipt = answer_for(c, docs, q)
    require(course.approved()[2] == ver, "材料已变更")
    members(c)
    plan = call(*reply_args(mid, text), "--dry-run")
    api = plan["data"]["api"][0]
    require(
        plan.get("dry_run")
        and api["url"].endswith("/" + mid + "/reply")
        and json.loads(api["body"]["content"])["text"] == text,
        "回复预检失败",
    )
    return dict(status="dry_run", answer=text, refs=receipt["refs"], receipt=receipt)


def reply(mid, answer):
    data = call(*reply_args(mid, answer))["data"]
    return data["message_id"]


def process(db, mid):
    row = db.execute(
        "select status,version,query,answer from jobs where id=?", (mid,)
    ).fetchone()
    require(row, "未找到该消息")
    status, ver, q, answer = row
    if status not in ("queued", "prepared"):
        return status
    c, docs, v = course.approved()
    require(ver == v, "课程已变化")
    require(identity(c) == c["bot"], "应用不匹配")
    members(c)
    if status == "queued":
        if not db.execute(
            "update jobs set status='running' where id=? and status='queued'",
            (mid,),
        ).rowcount:
            return "duplicate"
        answer, audit = answer_for(c, docs, q)
        db.execute(
            "update jobs set status='prepared',query=NULL,answer=?,audit=? where id=?",
            (answer, json.dumps(audit), mid),
        )
    require(identity(c) == c["bot"], "机器人身份发生变化")
    members(c)
    require(course.approved()[2] == ver, "课程已撤销")
    if not db.execute(
        "update jobs set status='sending' where id=? and status='prepared'", (mid,)
    ).rowcount:
        return "duplicate"
    receipt = reply(mid, answer)
    require(receipt and receipt.startswith("om_"), "回执未知")
    db.execute(
        "update jobs set status='sent',answer=NULL,reply=? where id=?", (receipt, mid)
    )
    return "sent"


def accept(db, e, expected=None):
    c, _, ver = course.approved()
    require(expected is None or expected == ver, "监听授权已改变")
    q = question(c, c["bot"], e)
    if not q:
        return "ignored"
    mid = e["message_id"]
    added = db.execute(
        "insert or ignore into jobs values(?,'queued',?,?,?,NULL,NULL,NULL)",
        (mid, ver, time.time(), q),
    )
    if not added.rowcount:
        return "duplicate"
    return process(db, mid)


def handle(db, c, ver, event, mode):
    if not question(c, c["bot"], event):
        return "ignored"
    binding(ver)
    if mode == "receive":
        members(c)
        return "received"
    require(mode == "reply", "未知监听模式")
    return accept(db, event, expected=ver)


def binding(expected):
    try:
        c, _, ver = course.approved()
    except (FileNotFoundError, ValueError) as error:
        if expected is None:
            raise
        raise ApprovalChanged("课程来源或授权待核对") from error
    if expected is not None and expected != ver:
        raise ApprovalChanged("课程变更后需要重新绑定服务")
    return c, ver


def run(once=False, *, mode="reply", expected=None, notify=None, stop=None):
    stop = stop or threading.Event()
    with (HOME / "listener.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        c, ver = binding(expected)
        if identity(c) != c["bot"]:
            raise ApprovalChanged("机器人身份不匹配")
        members(c)
        if notify:
            notify(
                authorized_until=c["expires"],
                listener="connecting",
                lesson_edition=c.get("edition", "")[:12],
            )
        args = [cli(), "--profile", PROFILE, "event", "consume", EVENT, "--as", "bot"]
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as p:
            db = ledger()
            inbox = queue.Queue(maxsize=100)
            done = threading.Event()
            connected = threading.Event()
            last_change = time.monotonic()

            def progress(**fields):
                if notify:
                    notify(**fields)
                else:
                    print(
                        fields.get("listener") or fields.get("last_event"), flush=True
                    )

            def diagnostics():
                nonlocal last_change
                for line in p.stderr:
                    if done.is_set():
                        return
                    if "[event] ready" in line or "websocket: connected" in line:
                        connected.set()
                        progress(listener="subscribed", listener_error=None)
                    elif "disconnect" in line or "reconnecting" in line:
                        if connected.is_set():
                            last_change = time.monotonic()
                        connected.clear()
                        progress(listener="reconnecting")

            def incoming():
                try:
                    for raw in p.stdout:
                        if done.is_set():
                            break
                        try:
                            event = json.loads(raw)
                            if question(c, c["bot"], event):
                                while not done.is_set():
                                    try:
                                        inbox.put(event, timeout=1)
                                        break
                                    except queue.Full:
                                        pass
                        except (ValueError, TypeError, AttributeError):
                            progress(last_event="invalid_event")
                finally:
                    done.set()

            readers = [
                threading.Thread(target=fn, daemon=True)
                for fn in (diagnostics, incoming)
            ]
            for t in readers:
                t.start()
            try:
                recheck = time.monotonic() + 60
                check_members = time.monotonic() + 600
                while not stop.is_set():
                    if done.is_set() and inbox.empty():
                        raise ValueError("飞书监听已断开")
                    if not connected.is_set() and time.monotonic() - last_change > 90:
                        raise TimeoutError("等待事件连接超时")
                    if (
                        not course.current(c)
                        or not course.STAMP.exists()
                        or course.STAMP.read_text() != ver
                    ):
                        raise ApprovalChanged("课程已过期或变更")
                    if time.monotonic() >= recheck:
                        binding(ver)
                        expire(db)
                        recheck = time.monotonic() + 60
                    if time.monotonic() >= check_members:
                        members(c)
                        check_members = time.monotonic() + 600
                    try:
                        event = inbox.get(timeout=1)
                    except queue.Empty:
                        continue
                    try:
                        status = handle(db, c, ver, event, mode)
                        progress(
                            last_event=status, event_error=None, event_time=time.time()
                        )
                        if once and status in ("sent", "received"):
                            return
                    except Exception as error:
                        progress(
                            last_event="failed",
                            event_error=type(error).__name__,
                            event_time=time.time(),
                        )
                        if once or isinstance(error, ApprovalChanged):
                            raise
            finally:
                done.set()
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                for t in readers:
                    t.join(2)
                db.close()


def create_course(chat, model, days):
    require(not course.FILE.exists(), "已有课程，请审阅并编辑本地 course.json")
    require(
        chat and chat.startswith("oc_") and model and 0 < days <= 365,
        "需要有效群 ID、模型与有效期",
    )
    c = dict(
        chat=chat,
        app=json.loads(CONFIG.read_text())["app_id"],
        model=model,
        expires=int(time.time()) + days * 86400,
        sources=[],
    )
    c["bot"] = identity(c)
    m = call(
        "im", "+chat-members-list", "--chat-id", chat, "--as", "bot", "--page-all"
    )["data"]
    c["users"] = [x["member_id"] for x in m["users"]]
    members(c)
    with desktop.server() as (rpc, _):
        c["project"] = desktop.project(rpc, True)
    with course.FILE.open("x") as f:
        json.dump(c, f, indent=2)
    return dict(path=str(course.FILE), members=len(c["users"]), project=c["project"])


def audit():
    path = HOME / "deliveries.sqlite"
    if not path.exists():
        return []
    from contextlib import closing

    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return [
            dict(
                message=mid,
                status=status,
                reply=reply_id,
                receipt=json.loads(audit or "{}"),
            )
            for mid, status, reply_id, audit in db.execute(
                "select id,status,reply,audit from jobs order by created desc limit 50"
            )
        ]
