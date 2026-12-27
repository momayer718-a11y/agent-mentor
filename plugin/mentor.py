import argparse
import json
import os
import subprocess
import sys
from setup_feishu import CONFIG, HERE, doctor, setup, launch
from permissions import apply_url
import archive
import course
import gateway
from preview import preview


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument(
        "command",
        choices=[
            "setup",
            "doctor",
            "permissions",
            "inventory",
            "sync",
            "search",
            "preview",
            "classroom",
            "add",
            "review",
            "approve",
            "revoke",
            "ask",
            "listen",
            "audit",
            "resume",
            "rehearse",
        ],
    )
    p.add_argument("--app-id")
    p.add_argument("--query")
    p.add_argument("--file", type=type(HERE))
    p.add_argument("--chat")
    p.add_argument("--model")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--kind", choices=["document", "codex", "claude", "feishu"])
    p.add_argument("--title")
    p.add_argument("--range")
    p.add_argument("--session")
    p.add_argument("--line", type=int)
    p.add_argument("--doc")
    p.add_argument("--digest")
    p.add_argument("--message")
    p.add_argument("--once", action="store_true")
    args = p.parse_args()
    if args.command == "classroom":
        data = gateway.create_course(args.chat, args.model, args.days)
    if args.command == "add":
        data = course.add(
            args.kind,
            args.title,
            args.range,
            args.file,
            args.session,
            args.line,
            args.doc,
        )
    if args.command == "review":
        course.release()
        return 0
    if args.command == "approve":
        if not args.digest:
            p.error("需指定 --digest")
        data = dict(approved=course.release(args.digest))
    if args.command == "revoke":
        course.STAMP.unlink(missing_ok=True)
        data = dict(status="revoked")
    if args.command == "ask":
        if not args.query or not course.clean(args.query):
            p.error("请输入已脱敏问题")
        c, docs, v = course.approved()
        hits = course.retrieve(args.query, docs)
        if not hits:
            return print("没有匹配材料")
        result, audit = gateway.desktop.teach(
            c["project"], c["model"], args.query, hits
        )
        data = dict(answer=course.render(result, hits), receipt=audit)
    if args.command == "listen":
        gateway.run(args.once)
        return 0
    if args.command == "rehearse":
        data = gateway.rehearsal(args.query or "")
    if args.command == "audit":
        data = gateway.audit()
    if args.command == "resume":
        if not args.message:
            p.error("需指定 --message")
        data = dict(status=gateway.process(gateway.ledger(), args.message))
    if args.command == "setup":
        return 0 if setup(args.app_id) else 1
    if args.command == "permissions":
        launch(apply_url(args.app_id or json.loads(CONFIG.read_text())["app_id"]))
        return 0
    if args.command == "doctor":
        ok = doctor(json.loads(CONFIG.read_text())["app_id"])
        print(
            "权限及事件预检通过，尚需验证群可见范围和真实收发。" if ok else "尚未就绪"
        )
        return 0 if ok else 1
    if args.command == "inventory":
        data = archive.inventory()
    if args.command == "sync":
        data = archive.sync()
    if args.command == "search":
        data = archive.search(args.query or "")
    if args.command == "preview":
        data = preview(**json.loads((args.file or HERE / "demo.json").read_text()))
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return int(bool(data.get("failed"))) if isinstance(data, dict) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print(
            "未完成。",
            "请求超时" if isinstance(exc, subprocess.TimeoutExpired) else str(exc),
            file=sys.stderr,
        )
        sys.exit(1)
