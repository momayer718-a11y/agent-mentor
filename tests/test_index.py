"""All tests use synthetic sessions, an isolated registry and no network."""

import contextlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from compression import zstd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import archive as ar
import selection as sel


def row(kind, **payload):
    return json.dumps(dict(type=kind, payload=payload), ensure_ascii=False) + "\n"


def message(body, role="user"):
    return row(
        "response_item",
        type="message",
        role=role,
        content=[dict(type="input_text", text=body)],
    )


class Index(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.c = self.root / "codex"
        self.a = self.root / "claude"
        self.h = self.root / "state"
        self.f = self.c / "sessions"
        self.f.mkdir(parents=True)
        (self.c / "archived_sessions").mkdir()
        (self.a / "projects").mkdir(parents=True)
        self.enterContext(patch.object(ar, "HOME", self.h))
        self.enterContext(
            patch.dict(
                os.environ,
                {"CODEX_HOME": str(self.c), "CLAUDE_CONFIG_DIR": str(self.a)},
            )
        )
        self.reg = self.enterContext(
            contextlib.closing(sqlite3.connect(self.c / "state_9.sqlite"))
        )
        self.reg.executescript("""
        CREATE TABLE projects(id text, name text);
        CREATE TABLE project_roots(project_id text, path text);
        CREATE TABLE threads(id text,project_id text,cwd text,archived int,attached_thread_parent_id text);
        CREATE TABLE thread_spawn_edges(parent_thread_id text,child_thread_id text);
        INSERT INTO projects VALUES('p','个人笔记'),('teach','Mentor Classroom'),('dev','Agent Mentor');
        INSERT INTO project_roots VALUES('p','/work/p'),('p','/other/p'),('teach','/classroom'),('dev','/plugin');
        """)
        sel.atomic(self.h / "scope.json", sel.DEFAULT)

    def codex(self, sid, cwd="/work", body="索引测试", **kw):
        p = self.f / (sid + ".jsonl")
        p.write_text(row("session_meta", id=sid, cwd=cwd, **kw) + message(body))
        return p

    def config(self, **opts):
        settings = dict(
            apply=True,
            mode=None,
            subagents=None,
            include=[],
            uninclude=[],
            exclude=[],
            restore=[],
            exclude_project=[],
            restore_project=[],
        )
        return sel.modify(self.h, SimpleNamespace(**(settings | opts)))

    def ids(self, q="索引测试"):
        return {d["id"] for d in ar.search(q)}

    def test_project_by_id_roots_forks_and_restore(self):
        self.codex("primary", "/external")
        self.codex("branch", "/shared", forked_from_id="primary")
        self.codex("child", "/shared", source={"subagent": {}})
        self.codex("a", "/work/p/nested")
        self.codex("b", "/other/p")
        self.codex("close", "/work/plus")
        self.codex(
            "workspace", "/external", runtime_workspace_roots=["/other/p/nested"]
        )
        self.reg.executescript("""
        INSERT INTO threads VALUES('primary','p','/external',1,NULL);
        INSERT INTO threads VALUES('branch',NULL,'/shared',0,'primary');
        INSERT INTO thread_spawn_edges VALUES('branch','child');
        """)
        self.assertEqual(ar.sync()["covered"], 7)
        self.assertFalse(
            self.config(exclude_project=["个人笔记"], apply=False)["applied"]
        )
        self.assertEqual(ar.policy()["projects"], {})
        self.config(exclude_project=["个人笔记"])
        self.assertFalse(ar.report()["scope_current"])
        self.assertFalse(ar.search("索引测试"))
        stats = ar.sync()
        self.assertEqual(stats["excluded_sessions"], 6)
        self.assertEqual(self.ids(), {"close"})
        self.assertEqual(stats["stored_files"], 1)
        self.reg.executescript(
            "update projects set name='更名' where id='p'; update project_roots set path='/moved' where project_id='p';"
        )
        self.codex("new", "/moved")
        self.assertEqual(ar.sync()["covered"], 1)
        self.config(restore_project=["p"])
        self.assertEqual(ar.sync()["covered"], 8)
        self.assertTrue(ar.report()["scope_current"])

    def test_scope_validation_defaults_and_duplicate_names(self):
        (self.h / "scope.json").unlink()
        with self.assertRaises(ValueError):
            self.config()
        self.assertFalse((self.h / "scope.json").exists())
        with self.assertRaises(ValueError):
            self.config(mode="all_except", exclude=["relative"])
        self.reg.executescript("insert into projects values('other','个人笔记');")
        with self.assertRaises(ValueError):
            self.config(mode="all_except", exclude_project=["个人笔记"])
        self.config(mode="allow_only", include=["/work"], exclude=["/work/hidden"])
        self.codex("main")
        self.codex("denied", "/work/hidden")
        self.codex("outside", "/work-else")
        self.assertEqual(ar.sync()["covered"], 1)
        self.assertEqual(self.ids(), {"main"})
        self.config(restore=["/work/hidden"])
        self.assertEqual(ar.sync()["covered"], 2)
        self.assertEqual((self.h / "scope.json").stat().st_mode & 0o777, 0o600)
        self.config(uninclude=["/work"])
        self.assertEqual(ar.sync()["covered"], 0)

    def test_implicit_exclusions_and_sensitive_path(self):
        for i, path in enumerate(
            [
                "/classroom",
                "/plugin/src",
                str(self.h / "classroom"),
                "/app/Agent Mentor/a",
                "/test/.ssh",
                "/test/sk-" + "a" * 24,
            ]
        ):
            self.codex("omit" + str(i), path)
        self.codex("normal", "/work/task-generation-helpers")
        self.codex("own", "/tmp/other", project_id="dev")
        self.codex("missing", "/work", parent_thread_id="removed")
        self.assertEqual(ar.sync()["excluded"], 8)
        self.assertEqual(self.ids(), {"normal"})
        self.assertNotIn("a" * 24, str(ar.inventory()))

    def test_inheritance_late_deny_purges_copies(self):
        self.codex("child", parent_thread_id="parent")
        p = self.codex("parent")
        other = self.c / "archived_sessions/copy.jsonl.zst"
        other.write_bytes(zstd.compress(p.read_bytes()))
        stats = ar.sync()
        self.assertEqual(
            (stats["covered"], stats["files"], stats["compressed"]), (2, 3, 1)
        )
        self.assertEqual(len(ar.search("索引测试")), 2)
        self.config(exclude=["/private-x"])
        with p.open("a") as f:
            f.write(row("turn_context", cwd="/private-x"))
        stats = ar.sync()
        self.assertEqual(stats["stored_files"], 0)
        self.assertEqual(stats["records"], 0)
        self.assertEqual(stats["reasons"], {"mixed_workspace": 1, "excluded_parent": 1})
        self.assertFalse(self.ids())

    def test_growing_file_stable_snapshot(self):
        p = self.codex("live")
        orig = ar.ingest

        def race(*a):
            with p.open("a") as f:
                f.write(message("新增数据"))
            return orig(*a)

        with patch.object(ar, "ingest", side_effect=race):
            self.assertEqual(ar.sync()["failed"], 0)
        self.assertTrue(self.ids())
        self.assertFalse(self.ids("新增数据"))
        self.assertEqual(ar.sync()["appended"], 1)
        self.assertEqual(self.ids("新增数据"), {"live"})
        with patch.object(
            ar, "binary", side_effect=AssertionError("unchanged file reopened")
        ):
            self.assertEqual(ar.sync()["unchanged"], 1)

    def test_rewrite_append_truncate_replace_and_delete(self):
        p = self.codex("rewrite")
        ar.sync()
        p.write_text(
            p.read_text().replace("索引测试", "内部培训") + message("增加一行")
        )
        self.assertEqual(ar.sync()["appended"], 0)
        self.assertFalse(self.ids())
        self.assertEqual(self.ids("内部培训"), {"rewrite"})
        self.codex("rewrite", body="仅一行")
        self.assertEqual(ar.sync()["records"], 1)
        tmp = self.codex("swap", body="替换内容")
        tmp.replace(p)
        self.assertEqual(ar.sync()["records"], 1)
        self.assertEqual(self.ids("替换内容"), {"swap"})
        p.unlink()
        self.assertEqual(ar.sync()["removed"], 1)
        self.assertFalse(self.ids("替换内容"))

    def test_malformed_file_other_sources_survive_and_recover(self):
        p = self.codex("bad")
        self.codex("good")
        ar.sync()
        with p.open("a") as f:
            f.write('{"incomplete":')
        s = ar.sync()
        self.assertEqual(s["failed"], 1)
        self.assertNotIn(str(p), str(s["errors"]))
        self.assertEqual(self.ids(), {"good"})
        with p.open("a") as f:
            f.write("1}\n")
        self.assertEqual(ar.sync()["covered"], 2)
        self.assertEqual(self.ids(), {"bad", "good"})

    def test_roles_and_execution_facts_only(self):
        p = self.codex("types", body="答疑密码=MASKME")
        with p.open("a") as f:
            f.write(message("MASKME", "developer") + message("MASKME", "system"))
            f.write(row("response_item", type="reasoning", summary="MASKME"))
            f.write(
                row(
                    "response_item",
                    type="function_call",
                    name="run_task",
                    arguments="MASKME",
                )
            )
            f.write(
                row(
                    "response_item",
                    type="function_call_output",
                    output="Process exited with code 7\nMASKME",
                )
            )
            f.write(message("回答内容", "assistant"))
            f.write(message("<environment_context>MASKME</environment_context>"))
        self.assertEqual(ar.sync()["records"], 4)
        self.assertFalse(ar.search("MASKME"))
        self.assertEqual(ar.search("run_task")[0]["role"], "tool")
        self.assertEqual(ar.search("exit_code 7")[0]["role"], "result")
        self.assertEqual(ar.search("答疑")[0]["role"], "user")

    def test_claude_shared_id_and_nested_tool_calls(self):
        main = self.a / "projects" / "primary.jsonl"
        child = self.a / "projects/primary/subagents/worker.jsonl"
        child.parent.mkdir(parents=True)

        def log(text):
            return (
                json.dumps(
                    dict(
                        sessionId="primary",
                        cwd="/work",
                        type="assistant",
                        message=dict(
                            role="assistant",
                            content=[
                                dict(type="text", text=text),
                                dict(type="tool_use", name="read_note", input="MASKME"),
                                dict(type="tool_result", content="MASKME"),
                            ],
                        ),
                    )
                )
                + "\n"
            )

        main.write_text(log("主线程"))
        child.write_text(log("辅助线程"))
        self.assertEqual(ar.sync()["records"], 6)
        self.assertEqual(self.ids("辅助线程"), {"primary"})
        self.assertFalse(self.ids("MASKME"))
        self.config(subagents=False)
        self.assertEqual(ar.sync()["records"], 3)
        self.assertEqual(self.ids("主线程"), {"primary"})
        self.assertFalse(self.ids("辅助线程"))

    def test_link_escape_and_bad_registry(self):
        p = self.codex("original")
        (self.f / "alias.jsonl").symlink_to(p)
        (self.f / "loop").symlink_to(self.c, target_is_directory=True)
        self.assertEqual(ar.sync()["files"], 1)
        self.config(exclude_project=["p"])
        self.reg.executescript("drop table projects;")
        with self.assertRaises(ValueError):
            ar.sync()
        with self.assertRaises(ValueError):
            ar.search("索引")

    def test_scope_changed_during_sync_blocks_stale_query(self):
        self.codex("live")
        ar.sync()
        self.codex("new")
        old = ar.ingest

        def change(*args):
            result = old(*args)
            self.config(exclude=["/work"])
            return result

        with (
            patch.object(ar, "ingest", side_effect=change),
            self.assertRaises(ValueError),
        ):
            ar.sync()
        self.assertFalse(self.ids())
        self.assertEqual(ar.sync()["records"], 0)

    def test_approved_source_rechecks_mixed_session_and_catalogue(self):
        p = self.codex("main")
        self.config(exclude=["/off"])
        ar.sync()
        self.assertTrue(ar.allowed_source("codex", p, ar.policy()))
        with p.open("a") as stream:
            stream.write(row("turn_context", cwd="/off"))
        ar.sync()
        self.assertFalse(ar.allowed_source("codex", p, ar.policy()))
        self.assertFalse(self.ids())

    def test_thread_reassigned_before_next_poll(self):
        self.codex("main")
        self.codex("child", parent_thread_id="main")
        self.config(exclude_project=["p"])
        ar.sync()
        self.assertEqual(self.ids(), {"main", "child"})
        self.reg.executescript("insert into threads values('main','p','/work',0,NULL);")
        self.assertFalse(self.ids())
        self.assertEqual(ar.sync()["stored_files"], 0)

    def test_migrate_prior_cache(self):
        with contextlib.closing(sqlite3.connect(self.h / "private.sqlite")) as db:
            db.executescript(
                "create table files(path text); create virtual table chunks using fts5(body); insert into chunks values('obsolete');"
            )
        self.codex("main")
        self.assertEqual(ar.sync()["covered"], 1)
        self.assertEqual(self.ids(), {"main"})
        self.assertFalse(ar.search("obsolete"))
        with contextlib.closing(ar.readonly()) as db:
            self.assertFalse(
                db.execute(
                    "select name from sqlite_master where name in ('files','chunks')"
                ).fetchall()
            )
