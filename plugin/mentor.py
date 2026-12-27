import argparse
import json
import os
import sqlite3
import subprocess
import sys

import archive
import course
import gateway
import knowledge
import resident
import selection
from permissions import apply_url
from preview import preview
from setup_feishu import CONFIG, HERE, doctor, launch, setup


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(
        allow_abbrev=False, description="管理教师私库、获准课程和飞书教学监听。"
    )
    p.add_argument(
        "command",
        choices=[
            "setup",
            "doctor",
            "permissions",
            "inventory",
            "sync",
            "projects",
            "scope",
            "coverage",
            "service",
            "knowledge",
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
    p.add_argument(
        "--until-revoked",
        action="store_true",
        help="审阅或批准持续课程，直至撤销或范围变化",
    )
    p.add_argument("--message")
    p.add_argument("--once", action="store_true")
    p.add_argument(
        "action",
        nargs="?",
        choices=[
            "install",
            "restart",
            "stop",
            "status",
            "scan",
            "report",
            "inspect",
            "find",
            "lookup",
            "template",
            "build",
            "trace",
        ],
    )
    p.add_argument("--batch", help="私有会话批次摘要")
    p.add_argument(
        "--edition", help="教材版本摘要，使用 none 可在审阅时移除课程中的经验库"
    )
    p.add_argument("--lesson", help="教师追溯课号")
    p.add_argument("--mode", choices=["all_except", "allow_only"])
    for key in (
        "include",
        "uninclude",
        "exclude",
        "restore",
        "exclude-project",
        "restore-project",
    ):
        p.add_argument("--" + key, action="append", default=[])
    p.add_argument("--subagents", action=argparse.BooleanOptionalAction)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--interval", type=int)
    p.add_argument("--listen", choices=["off", "receive", "reply"])
    args = p.parse_args()
    if args.action and args.command not in ("service", "knowledge"):
        p.error("子命令只适用于 service 和 knowledge")
    if args.command == "service" and args.action not in (
        None,
        "install",
        "restart",
        "stop",
        "status",
    ):
        p.error("无效的服务操作")
    if args.edition and args.command not in ("knowledge", "review", "approve"):
        p.error("--edition 只适用于 knowledge、review 与 approve")
    if (args.batch or args.lesson) and args.command != "knowledge":
        p.error("--batch、--lesson 只适用于 knowledge")
    if (args.listen or args.interval is not None) and (args.command, args.action) != (
        "service",
        "install",
    ):
        p.error("--listen 和 --interval 只适用于 service install")
    if args.command != "scope" and any(
        (
            args.mode,
            args.exclude,
            args.restore,
            args.exclude_project,
            args.restore_project,
            args.include,
            args.uninclude,
            args.subagents is not None,
            args.apply,
        )
    ):
        p.error("范围选项只能用于 scope，应用范围后会自动同步")
    if args.until_revoked and args.command not in ("review", "approve"):
        p.error("--until-revoked 仅适用于 review 与 approve")
    if args.command == "service":
        data = resident.manage(
            args.action or "status",
            args.listen,
            60 if args.interval is None else args.interval,
        )
    if args.command == "knowledge":
        data = knowledge.command(args)
    if args.command == "projects":
        data = archive.projects()
    if args.command == "coverage":
        data = archive.report()
    if args.command == "scope":
        data = selection.modify(archive.HOME, args)
        scope = data["scope"]
        for key in ("include", "exclude"):
            scope[key] = [archive.label(x) for x in scope[key]]
        scope["projects"] = {
            k: [archive.label(x) for x in paths]
            for k, paths in scope["projects"].items()
        }
        if args.apply:
            data["sync"] = archive.sync()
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
        course.release(until_revoked=args.until_revoked, edition=args.edition)
        return 0
    if args.command == "approve":
        if not args.digest:
            p.error("需指定 --digest")
        data = dict(
            approved=course.release(
                args.digest, until_revoked=args.until_revoked, edition=args.edition
            )
        )
    if args.command == "revoke":
        course.STAMP.unlink(missing_ok=True)
        data = dict(status="revoked")
    if args.command == "ask":
        if not args.query or not course.clean(args.query):
            p.error("请输入已脱敏问题")
        c, docs, v = course.approved()
        answer, audit = gateway.answer_for(c, docs, args.query)
        if course.approved()[2] != v:
            raise ValueError("课程已变化")
        data = dict(answer=answer, receipt=audit)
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
    return (
        int(bool(data.get("failed") or data.get("sync", {}).get("failed")))
        if isinstance(data, dict)
        else 0
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        KeyError,
        sqlite3.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        print(
            "未完成。",
            "请求超时" if isinstance(exc, subprocess.TimeoutExpired) else str(exc),
            file=sys.stderr,
        )
        sys.exit(1)
