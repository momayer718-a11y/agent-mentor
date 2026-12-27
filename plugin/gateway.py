"""Bounded Feishu ingress, persistent one-shot delivery and receipts."""

import fcntl
import json
import re
import sqlite3
import subprocess
import time
import course
import desktop
from desktop import require
from setup_feishu import HOME, CONFIG, PROFILE, cli, call, profile_id, EVENT


def identity(c):
    app = json.loads(CONFIG.read_text())["app_id"]
    require(app == profile_id() == c["app"], "飞书应用不匹配")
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
        and not m.get("truncations")
        and {x["member_id"] for x in m["users"]} == set(c["users"])
        and [b["app_id"] for b in m["bots"]] == [c["app"]],
        "接收群成员已变化",
    )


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
    db.execute(
        "update jobs set status='expired',query=NULL,answer=NULL where created<? and status in ('queued','prepared','running')",
        (time.time() - 86400,),
    )
    db.execute(
        "update jobs set answer=NULL where created<? and status='sending'",
        (time.time() - 86400,),
    )
    return db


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
    evidence = course.retrieve(q, docs)
    require(evidence, "没有匹配材料")
    result, receipt = desktop.teach(c["project"], c["model"], q, evidence)
    text = course.render(result, evidence)
    require(course.approved()[2] == ver, "材料已变更")
    plan = call(*reply_args(mid, text), "--dry-run")
    api = plan["data"]["api"][0]
    require(
        plan.get("dry_run")
        and api["url"].endswith("/" + mid + "/reply")
        and json.loads(api["body"]["content"])["text"] == text,
        "回复预检失败",
    )
    return dict(status="dry_run", answer=text, refs=result["refs"], receipt=receipt)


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
        evidence = course.retrieve(q, docs)
        audit = {}
        if not db.execute(
            "update jobs set status='running' where id=? and status='queued'",
            (mid,),
        ).rowcount:
            return "duplicate"
        if evidence:
            result, audit = desktop.teach(c["project"], c["model"], q, evidence)
        else:
            result = {"answer": "", "refs": []}
        answer = course.render(result, evidence)
        audit.update(refs=result["refs"], sources=[x["kind"] for x in evidence])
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


def accept(db, e):
    c, _, ver = course.approved()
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


def run(once=False):
    with (HOME / "listener.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        c, _, ver = course.approved()
        require(identity(c) == c["bot"], "机器人身份不匹配")
        members(c)
        db = ledger()
        args = [cli(), "--profile", PROFILE, "event", "consume", EVENT, "--as", "bot"]
        with subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        ) as p:
            try:
                for line in p.stdout:
                    try:
                        e = json.loads(line)
                        if not question(c, c["bot"], e):
                            continue
                        require(course.approved()[2] == ver, "需重启监听")
                        status = accept(db, e)
                        print(status, flush=True)
                        if once and status == "sent":
                            return
                    except Exception as error:
                        print(
                            "处理失败，请检查本地回执", type(error).__name__, flush=True
                        )
                        if once:
                            raise
                raise ValueError("飞书监听已断开")
            finally:
                p.terminate()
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
    with ledger() as db:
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
