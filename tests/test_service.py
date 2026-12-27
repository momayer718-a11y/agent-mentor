"""Exercise the resident workers without launchctl, a real profile or live messages."""

import contextlib
import io
import json
import os
import plistlib
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import archive
import course
import gateway as g
import resident as r
import selection


class Service(unittest.TestCase):
    def setUp(self):
        self.h = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for obj in (r, archive, g, course):
            self.enterContext(patch.object(obj, "HOME", self.h))
        for obj, attr, name in [
            (r, "STATUS", "resident.json"),
            (r, "PLIST", "test.plist"),
            (course, "FILE", "course.json"),
            (course, "STAMP", "approval"),
        ]:
            self.enterContext(patch.object(obj, attr, self.h / name))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "CODEX_HOME": str(self.h / "codex"),
                    "CLAUDE_CONFIG_DIR": str(self.h / "claude"),
                },
            )
        )
        selection.atomic(self.h / "scope.json", selection.DEFAULT)
        self.doc = self.h.parent / (self.h.name + ".md")
        self.addCleanup(self.doc.unlink, missing_ok=True)
        self.doc.write_text("课堂示例")
        cfg = dict(
            app="cli_demo",
            project="pid",
            users=["ou_one"],
            bot="ou_bot",
            model="demo",
            chat="oc_chat",
            expires=int(time.time()) + 100,
            sources=[
                dict(kind="document", title="讲义", range=[1, 1], path=str(self.doc))
            ],
        )
        selection.atomic(course.FILE, cfg)
        self.ver = course.release(course.snapshot()[2])
        self.event = dict(
            type=g.EVENT,
            sender_type="user",
            sender_id="ou_one",
            message_id="om_123",
            chat_type="group",
            chat_id="oc_chat",
            mentions=[{"id": "ou_bot"}],
            message_type="text",
            content="课堂示例",
        )
        self.enterContext(patch.object(g, "identity", return_value="ou_bot"))
        self.members = self.enterContext(patch.object(g, "members"))
        self.send = self.enterContext(patch.object(g, "reply", return_value="om_reply"))
        self.enterContext(patch.object(g, "cli", return_value="/test/lark-cli"))
        self.model = self.enterContext(
            patch.object(
                g.desktop, "teach", return_value=({"answer": "示例", "refs": [1]}, {})
            )
        )

    def test_until_revoked_requires_exact_new_review(self):
        old = course.FILE.read_bytes()
        c, docs, v = course.snapshot(until_revoked=True)
        self.assertNotEqual(v, self.ver)
        self.assertEqual(old, course.FILE.read_bytes())
        with self.assertRaises(ValueError):
            course.release(self.ver, until_revoked=True)
        course.release(v, until_revoked=True)
        with patch.object(course.time, "time", return_value=10**11):
            self.assertEqual(course.approved()[2], v)
        with self.assertRaises(g.ApprovalChanged):
            g.binding(self.ver)
        course.STAMP.unlink()
        with self.assertRaises(g.ApprovalChanged):
            g.binding(v)

    def test_pinned_course_or_changed_audience(self):
        with contextlib.closing(g.ledger()) as db:
            c, docs, v = course.approved()
            for replace in [
                dict(chat_id="oc_wrong"),
                dict(sender_id="ou_other"),
                dict(mentions=[]),
                dict(sender_type="bot"),
            ]:
                self.assertEqual(
                    g.handle(db, c, v, self.event | replace, "reply"), "ignored"
                )
            selection.atomic(course.FILE, c | dict(users=["ou_two"]))
            course.release(course.snapshot()[2])
            with self.assertRaises(ValueError):
                g.handle(db, c, v, self.event, "reply")
            with self.assertRaises(g.ApprovalChanged):
                g.binding(v)
            self.assertFalse(g.audit())
            self.send.assert_not_called()

    def exercise_listener(self, mode):
        output = [dict(), self.event | dict(sender_id="ou_wrong"), self.event]
        fake = Mock()
        fake.stdout = io.StringIO(
            "broken!\n" + "".join(json.dumps(e) + "\n" for e in output)
        )
        fake.stderr = io.StringIO("[event] ready\n")
        changes = []
        with patch.object(
            g.subprocess, "Popen", return_value=contextlib.nullcontext(fake)
        ) as start:
            g.run(
                once=True,
                mode=mode,
                expected=self.ver,
                notify=lambda **kw: changes.append(kw),
            )
        args = start.call_args.args[0]
        self.assertEqual(args[1:3], ["--profile", "agent-mentor"])
        self.assertEqual(args[-1], "bot")
        fake.terminate.assert_called_once()
        self.assertTrue(any(x.get("listener") == "subscribed" for x in changes))
        self.assertNotIn("课堂示例", str(changes))
        return changes

    def test_receive_only(self):
        self.assertTrue(
            any(
                x.get("last_event") == "received"
                for x in self.exercise_listener("receive")
            )
        )
        self.model.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse(g.audit())

    def test_audience_drift_pauses_and_never_sends(self):
        self.members.side_effect = g.ApprovalChanged("changed")
        with contextlib.closing(g.ledger()) as db:
            c, _, v = course.approved()
            for mode in ("receive", "reply"):
                with self.assertRaises(g.ApprovalChanged):
                    g.handle(db, c, v, self.event, mode)
        self.model.assert_not_called()
        self.send.assert_not_called()

    def test_expired_jobs_cleaned_while_resident(self):
        with contextlib.closing(g.ledger()) as db:
            db.execute(
                "insert into jobs values('old','queued','v',0,'private',null,null,null)"
            )
            g.expire(db)
            self.assertEqual(
                db.execute("select status,query from jobs").fetchone(),
                ("expired", None),
            )

    def test_reply_real_mention_only(self):
        self.assertTrue(
            any(x.get("last_event") == "sent" for x in self.exercise_listener("reply"))
        )
        self.send.assert_called_once_with("om_123", "示例\n\n依据：讲义")
        self.assertEqual(g.audit()[0]["status"], "sent")
        with contextlib.closing(g.ledger()) as db:
            self.assertEqual(g.accept(db, self.event), "duplicate")
        self.send.assert_called_once()

    def test_supervisor_retries_without_raw_errors(self):
        changes = []
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, False, True]
        with patch.object(
            g, "run", side_effect=[TimeoutError("SECRET"), g.ApprovalChanged("SECRET")]
        ):
            r.listen_loop(stop, "reply", self.ver, lambda **kw: changes.append(kw))
        self.assertEqual(
            [x["listener"] for x in changes],
            ["checking", "retrying", "checking", "awaiting_approval"],
        )
        self.assertNotIn("SECRET", str(changes))
        self.assertEqual([x.args for x in stop.wait.call_args_list], [(3,), ()])

    def test_indexer_handles_failure_and_new_files(self):
        stop = threading.Event()
        folder = self.h / "codex/sessions"
        folder.mkdir(parents=True)
        msg = dict(
            type="response_item",
            payload=dict(type="message", role="user", content="增量测试"),
        )
        p = folder / "test.jsonl"
        first = (
            json.dumps(dict(type="session_meta", payload=dict(id="new", cwd="/work")))
            + "\n"
        )
        changes = []

        def update(**kw):
            changes.append(kw)

        def tick(_):
            if len(changes) == 2:
                p.write_text(first)
            elif len(changes) == 4:
                with p.open("a") as f:
                    f.write(json.dumps(msg) + "\n")
            else:
                stop.set()

        with patch.object(stop, "wait", side_effect=tick):
            r.index_loop(stop, 10, update)
        self.assertEqual([x["indexer"] for x in changes], ["syncing", "waiting"] * 3)
        self.assertEqual(archive.report()["appended"], 1)
        self.assertEqual(archive.search("增量")[0]["id"], "new")

    def test_definition_no_inherited_secrets(self):
        with (
            patch.dict(os.environ, {"ANY_API_KEY": "SECRET", "HTTP_PROXY": "SECRET"}),
            patch.object(r, "cli", return_value="/test/lark-cli"),
        ):
            doc = r.definition(self.h / "resident.py", "reply", 60, self.ver)
        self.assertTrue(doc["KeepAlive"] and doc["RunAtLoad"])
        self.assertEqual(doc["Umask"], 0o077)
        self.assertNotIn("SECRET", str(doc))
        self.assertNotIn("oc_chat", str(doc))
        self.assertIn(self.ver, doc["ProgramArguments"])
        self.assertEqual(plistlib.loads(plistlib.dumps(doc)), doc)

    def test_status_checks_pid_and_age(self):
        fake = SimpleNamespace(returncode=0, stdout=" state = running\n pid = 42\n")
        selection.atomic(r.STATUS, dict(pid=42, heartbeat=time.time(), mode="off"))
        with (
            patch.object(r.sys, "platform", "darwin"),
            patch.object(r, "launch", return_value=fake),
        ):
            self.assertEqual(r.status()["live"]["mode"], "off")
            selection.atomic(r.STATUS, dict(pid=40, heartbeat=time.time()))
            self.assertNotIn("live", r.status())
            selection.atomic(r.STATUS, dict(pid=42, heartbeat=time.time() - 80))
            self.assertNotIn("live", r.status())

    def test_launch_failure_restores_prior_definition(self):
        r.PLIST.write_bytes(b"prior version")
        with (
            patch.object(r.sys, "platform", "darwin"),
            patch.object(r, "unload"),
            patch.object(r, "launch", side_effect=[ValueError("boot"), None]) as call,
        ):
            with self.assertRaises(ValueError):
                r.manage("install", "off", 60)
        self.assertEqual(r.PLIST.read_bytes(), b"prior version")
        self.assertEqual(call.call_count, 2)

    def test_install_preflight(self):
        with (
            patch.object(r.sys, "platform", "darwin"),
            patch.object(r, "launch") as launch,
        ):
            with self.assertRaises(ValueError):
                r.manage("install", None, 60)
            with self.assertRaises(ValueError):
                r.manage("install", "off", 9)
            self.members.side_effect = ValueError("member drift")
            with self.assertRaises(ValueError):
                r.manage("install", "reply", 60)
            launch.assert_not_called()
            self.assertFalse(r.PLIST.exists())
