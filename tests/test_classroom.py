import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import gateway as g
import course as c
import desktop as d
import archive


class Classroom(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(archive.selection, "registry", return_value=({}, {}, {})))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        for obj, name, val in [
            (c, "FILE", self.home / "course.json"),
            (c, "STAMP", self.home / "approval"),
            (g, "HOME", self.home),
            (c, "HOME", self.home),
            (archive, "HOME", self.home),
        ]:
            self.enterContext(patch.object(obj, name, val))
        self.doc = self.root / "test.md"
        self.doc.write_text("二维码过期重新运行\n内部不公开段落\n")
        self.chat = self.root / "old.jsonl"
        self.chat.write_text(
            json.dumps(dict(type="session_meta", payload=dict(id="old", cwd="/work")))
            + "\n"
            + json.dumps(
                dict(
                    type="response_item",
                    payload=dict(
                        role="assistant",
                        type="message",
                        content=[dict(type="output_text", text="扫码版本通过四项测试")],
                    ),
                )
            )
            + "\n"
        )
        self.enterContext(
            patch.object(archive, "sources", return_value=[("codex", self.root)])
        )
        self.cfg = dict(
            chat="oc_demo",
            bot="ou_bot",
            users=["ou_user"],
            expires=int(time.time()) + 60,
            app="cli_demo",
            model="test",
            project="project",
            sources=[],
        )
        c.FILE.write_text(json.dumps(self.cfg))
        c.add("document", "操作文档", "1-1", path=self.doc)
        c.add("codex", "会话", "1-1", session="old", line=2)
        self.version = c.release(c.snapshot()[2])
        self.e = dict(
            type=g.EVENT,
            chat_id="oc_demo",
            chat_type="group",
            sender_id="ou_user",
            sender_type="user",
            message_id="om_one",
            message_type="text",
            mentions=[dict(id="ou_bot", key="@_user_1", name="Mentor")],
            content="@_user_1 扫码版本测试和二维码过期",
        )
        self.db = g.ledger()
        self.addCleanup(self.db.close)
        self.members = self.enterContext(patch.object(g, "members"))
        self.identity = self.enterContext(
            patch.object(g, "identity", return_value="ou_bot")
        )
        self.send = self.enterContext(patch.object(g, "reply", return_value="om_reply"))
        self.model = self.enterContext(
            patch.object(
                d,
                "teach",
                return_value=({"answer": "四项，重新运行", "refs": [1, 2]}, {}),
            )
        )

    def test_real_source_selection_and_replay(self):
        self.assertEqual(g.accept(self.db, self.e), "sent")
        self.assertEqual(g.accept(self.db, self.e), "duplicate")
        self.send.assert_called_once_with(
            "om_one", "四项，重新运行\n\n依据：操作文档、会话"
        )
        evidence = self.model.call_args.args[-1]
        self.assertEqual({r["kind"] for r in evidence}, {"codex", "document"})
        self.assertNotIn("内部不公开", str(evidence))
        self.assertEqual(
            self.db.execute("select query,answer,reply from jobs").fetchone(),
            (None, None, "om_reply"),
        )

    def test_deny(self):
        for change in [
            dict(chat_id="oc_other"),
            dict(sender_id="ou_other"),
            dict(sender_type="bot"),
            dict(mentions=[]),
            dict(mentions=[dict(id="ou_other")]),
            dict(chat_type="p2p"),
            dict(content="password=example"),
            dict(message_id="bad"),
        ]:
            self.assertEqual(g.accept(self.db, self.e | change), "ignored")
        self.model.assert_not_called()
        self.send.assert_not_called()

    def test_no_evidence(self):
        self.assertEqual(
            g.accept(self.db, self.e | dict(content="@_user_1 购物")), "sent"
        )
        self.model.assert_not_called()
        self.assertIn("没有足够依据", self.send.call_args.args[1])

    def test_file_change(self):
        self.doc.write_text("新版已生效")
        with self.assertRaises(ValueError):
            g.accept(self.db, self.e)
        self.send.assert_not_called()

    def test_revoke_during_generation(self):
        def revoke(*a):
            c.STAMP.unlink()
            return {"answer": "回答", "refs": [1]}, {}

        self.model.side_effect = revoke
        with self.assertRaises(FileNotFoundError):
            g.accept(self.db, self.e)
        self.send.assert_not_called()

    def test_members_change(self):
        self.members.side_effect = [None, ValueError("changed")]
        with self.assertRaises(ValueError):
            g.accept(self.db, self.e)
        self.send.assert_not_called()

    def test_no_resend_if_unknown(self):
        self.send.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            g.accept(self.db, self.e)
        self.assertEqual(g.process(self.db, "om_one"), "sending")
        self.send.assert_called_once()

    def test_bad_answer(self):
        for answer, refs in [
            ("answer", [7]),
            ("密钥=hidden", [1]),
            ("http://invalid", [1]),
        ]:
            with self.assertRaises(ValueError):
                c.render(dict(answer=answer, refs=refs), [dict(id=1, title="A")])

    def test_exclusion(self):
        (self.home / "scope.json").write_text(
            json.dumps(dict(mode="all_except", include=[], exclude=["/work"]))
        )
        with self.assertRaises(ValueError):
            c.approved()

    def test_project_guard(self):
        with (
            patch.object(d, "project", return_value="wrong"),
            self.assertRaises(ValueError),
        ):
            d.start(None, "project", "model")

    def test_expired(self):
        cfg = json.loads(c.FILE.read_text())
        cfg["expires"] = 1
        c.FILE.write_text(json.dumps(cfg))
        with self.assertRaises(ValueError):
            c.release(self.version)

    def test_feishu(self):
        with patch.object(
            c, "call", return_value={"data": {"document": {"content": "一\n二"}}}
        ) as fetch:
            self.assertEqual(
                c.extract(dict(kind="feishu", title="教程", token="abc", range=[2, 2]))[
                    "text"
                ],
                "二",
            )
            self.assertEqual(fetch.call_args.args[-1], "bot")

    def test_cli_format(self):
        args = g.reply_args("om_one", "回答")
        self.assertIn("bot", args)
        self.assertNotIn("user", args)
        self.assertEqual(args[args.index("--message-id") + 1], "om_one")
        self.assertEqual(args[-2], g.reply_args("om_one", "重试")[-2])
        self.assertNotEqual(args[-2], g.reply_args("om_two", "回答")[-2])

    def test_rehearsal_only(self):
        def dry(*args):
            self.assertIn("--dry-run", args)
            self.assertEqual(args[args.index("--as") + 1], "bot")
            return dict(
                dry_run=True,
                data=dict(
                    api=[
                        dict(
                            url="/messages/"
                            + args[args.index("--message-id") + 1]
                            + "/reply",
                            body=dict(
                                content=json.dumps(
                                    dict(text=args[args.index("--text") + 1])
                                )
                            ),
                        )
                    ]
                ),
            )

        with patch.object(g, "call", side_effect=dry):
            self.assertEqual(g.rehearsal("二维码过期和扫码版本")["status"], "dry_run")
        self.send.assert_not_called()
        self.assertEqual(g.audit(), [])
