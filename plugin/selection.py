"""Local project bindings. Only read metadata columns from the Codex registry."""

import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from setup_feishu import HERE

SECRET_PATH = re.compile(
    r"(?i)(?<![a-z0-9])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{10,}|/(?:\.ssh|\.aws|\.gnupg|\.env)(?:/|$)"
)
DEFAULT = dict(mode="all_except", include=[], exclude=[], subagents=True, projects={})


def atomic(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def registry():
    base = (
        Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        .expanduser()
        .resolve()
    )
    dbs = [p for p in base.glob("state_*.sqlite") if p.stem[6:].isdigit()]
    projects, threads, parents = {}, {}, defaultdict(set)
    if dbs:
        path = max(dbs, key=lambda p: int(p.stem[6:]))
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=4)
        try:
            db.execute("BEGIN")
            tables = {
                row[0]
                for row in db.execute(
                    "select name from sqlite_master where type='table'"
                )
            }
            if {"projects", "project_roots"} <= tables:
                for pid, name, root in db.execute(
                    "select p.id,p.name,r.path from projects p left join project_roots r on p.id=r.project_id"
                ):
                    group = projects.setdefault(pid, dict(name=name, roots=[]))
                    if root:
                        group["roots"].append(root)
            if "threads" in tables:
                columns = {r[1] for r in db.execute("pragma table_info(threads)")}
                fields = ",".join(
                    k if k in columns else "NULL"
                    for k in (
                        "id",
                        "project_id",
                        "cwd",
                        "archived",
                        "attached_thread_parent_id",
                    )
                )
                for sid, pid, cwd, archived, parent in db.execute(
                    "select " + fields + " from threads"
                ):
                    threads[sid] = (pid, cwd, archived)
                    if parent:
                        parents[sid].add(parent)
            if "thread_spawn_edges" in tables:
                for parent, sid in db.execute(
                    "select parent_thread_id,child_thread_id from thread_spawn_edges"
                ):
                    if parent:
                        parents[sid].add(parent)
        finally:
            db.close()
    return projects, threads, parents


def validate(cfg):
    if (
        cfg.get("mode") not in ("all_except", "allow_only")
        or type(cfg.get("subagents", False)) is not bool
    ):
        raise ValueError("请检查 mode 和 subagents")
    if not isinstance(cfg.get("projects", {}), dict) or any(
        not isinstance(k, str) or not k for k in cfg.get("projects", {})
    ):
        raise ValueError("projects 格式无效")
    if set(cfg) - {"mode", "include", "exclude", "projects", "subagents"}:
        raise ValueError("未知范围字段，请核对 scope.json")
    for entries in [
        cfg.get("include"),
        cfg.get("exclude"),
        *cfg.get("projects", {}).values(),
    ]:
        if not isinstance(entries, list) or any(
            not isinstance(p, str) or not Path(p).expanduser().is_absolute()
            for p in entries
        ):
            raise ValueError("范围需要绝对路径或 ~/ 开头的目录列表")
    return cfg


def read(home):
    return validate(json.loads((home / "scope.json").read_text()))


def modify(home, args):
    path = home / "scope.json"
    if not path.exists() and args.apply and not args.mode:
        raise ValueError("首次设置请明确选择 --mode all_except 或 --mode allow_only")
    cfg = read(home) if path.exists() else json.loads(json.dumps(DEFAULT))
    projects, _, _ = registry()
    if args.mode:
        cfg["mode"] = args.mode
    if args.subagents is not None:
        cfg["subagents"] = args.subagents
    cfg.setdefault("projects", {})
    for name in args.exclude_project + args.restore_project:
        candidates = [k for k, v in projects.items() if name == v["name"]]
        if name in cfg["projects"] or name in projects:
            candidates = [name]
        if len(candidates) != 1:
            raise ValueError("项目不存在或重名，请使用 projects 返回的完整 ID")
        key = candidates[0]
        if name in args.exclude_project:
            roots = projects.get(key, {}).get("roots", [])
            cfg["projects"][key] = sorted(set(cfg["projects"].get(key, []) + roots))
        else:
            cfg["projects"].pop(key, None)
    for what, adds, removes in [
        ("include", args.include, args.uninclude),
        ("exclude", args.exclude, args.restore),
    ]:
        paths = {str(Path(x).expanduser().resolve()) for x in cfg[what]}
        for item in adds + removes:
            p = Path(item).expanduser()
            if not p.is_absolute():
                raise ValueError("请使用绝对目录")
            if item in adds:
                paths.add(str(p.resolve()))
            else:
                paths.discard(str(p.resolve()))
        cfg[what] = sorted(paths)
    validate(cfg)
    Rules(home, cfg)
    if args.apply:
        atomic(path, cfg)
    return {"applied": args.apply, "scope": cfg}


def canonical(path):
    value = unicodedata.normalize("NFC", str(Path(path).expanduser().resolve()))
    return value.casefold() if os.uname().sysname == "Darwin" else value


def within(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


class Rules:
    def __init__(self, home, cfg, catalog=None):
        self.projects, self.threads, self.parents = (
            catalog if catalog is not None else registry()
        )
        self.cfg = validate(cfg)
        self.denied = set(cfg.get("projects", {}))
        self.denied.update(
            k
            for k, v in self.projects.items()
            if (v["name"] or "").casefold()
            in ("mentor classroom", "agent mentor", "agent-mentor")
        )
        if cfg.get("projects") and not self.projects:
            raise ValueError("无法核验项目登记，暂停同步与查询")
        roots = [
            home,
            Path.home() / ".agent-mentor",
            HERE,
            HERE.parent,
            *cfg["exclude"],
        ]
        if os.environ.get("MENTOR_SOURCE_ROOT"):
            roots.append(os.environ["MENTOR_SOURCE_ROOT"])
        for pid in self.denied:
            roots.extend(cfg.get("projects", {}).get(pid, []))
            roots.extend(self.projects.get(pid, {}).get("roots", []))
        self.blocked = {canonical(x) for x in roots}
        self.included = {canonical(x) for x in cfg["include"]}
        self.location = lru_cache(maxsize=2048)(self._location)

    def _location(self, cwd, extra=False):
        if not cwd or not Path(cwd).is_absolute():
            return "unknown_root"
        path = canonical(cwd)
        if SECRET_PATH.search(path) or SECRET_PATH.search(cwd):
            return "sensitive_path"
        if any(within(path, r) for r in self.blocked):
            return "excluded_root"
        if any(
            part.casefold() in ("agent mentor", "mentor classroom", "agent-mentor")
            for part in Path(path).parts
        ):
            return "mentor_workspace"
        if (
            not extra
            and self.cfg["mode"] == "allow_only"
            and not any(within(path, r) for r in self.included)
        ):
            return "outside_include"
        return ""

    def reason(self, meta):
        if meta.get("sub") and not self.cfg.get("subagents", False):
            return "subagent"
        sid = meta["sid"]
        if meta["host"] == "codex":
            pid, cwd, _ = self.threads.get(sid, (None, None, None))
            if pid in self.denied or meta.get("project") in self.denied:
                return "excluded_project"
            # A desktop project may have multiple roots, and a thread may run
            # outside all of them. An explicit project exclusion follows its ID.
            if cwd and (why := self.location(cwd)):
                return why
        for root in meta.get("roots", []):
            if why := self.location(root, True):
                return why
        return self.location(meta["cwd"])
