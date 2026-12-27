"""Private transcript catalogue. All paths and checkpoints stay on the teacher's Mac."""

import collections
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

import selection
from compression import zstd
from setup_feishu import HOME

LIMIT = 32 * 1024 * 1024
PARSER = 4
READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    EOFError,
    zstd.ZstdError,
    RecursionError,
)
SECRET = re.compile(r"""(?ix)
    (?:-----BEGIN\ [^-\n]*PRIVATE\ KEY-----[\s\S]*?(?:-----END\ [^-\n]*PRIVATE\ KEY-----|\Z))
    |(?:\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|bearer\s+|AKIA|eyJ)[\w./+=-]{6,})
    |(?:(?:(?:token|secret|password|passwd|cookie|authorization)|api[_-]?key|密钥|密码|device_code|user_code|flow_id)["'\s]*[:=]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+))
    |(?:https?://[^\s/]+:[^\s/]+@)
""")
INJECTED = re.compile(
    r"<(?:environment_context|permissions instructions|skills_instructions|app-context|system-reminder|INSTRUCTIONS)\b[^>]*>[\s\S]*?</(?:environment_context|permissions instructions|skills_instructions|app-context|system-reminder|INSTRUCTIONS)>"
)


def scrub(text):
    return SECRET.sub("[已遮盖]", text)


def label(path):
    return "[受保护目录]" if selection.SECRET_PATH.search(path) else scrub(path)


@contextmanager
def reader(path):
    with binary(path) as f:
        import io

        with io.TextIOWrapper(f, encoding="utf8") as text:
            yield text


def binary(path):
    return zstd.open(path, "rb") if path.suffix == ".zst" else path.open("rb")


def sources():
    c = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    a = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")).expanduser()
    return [
        ("codex", c / "sessions"),
        ("codex", c / "archived_sessions"),
        ("claude", a / "projects"),
    ]


def paths():
    def fail(exc):
        raise exc

    for host, root in sources():
        try:
            root.stat()
        except FileNotFoundError:
            continue
        base = root.resolve()
        for parent, dirs, files in os.walk(base, onerror=fail, followlinks=False):
            for name in files:
                if not name.endswith((".jsonl", ".jsonl.zst")):
                    continue
                p = Path(parent) / name
                if (
                    p.is_file()
                    and not p.is_symlink()
                    and p.resolve().is_relative_to(base)
                ):
                    yield host, p


def metadata(host, path):
    with binary(path) as f:
        for _ in range(50):
            line = f.readline(LIMIT + 1)
            if not line or len(line) > LIMIT:
                break
            r = json.loads(line)
            if host == "codex":
                if r.get("type") != "session_meta":
                    break
                m = r["payload"]
                sub = isinstance(m.get("source"), dict) and "subagent" in m["source"]
                parent = m.get("parent_thread_id") or m.get("forked_from_id")
                if sub and not parent:
                    src = m["source"]["subagent"]
                    if isinstance(src, dict):
                        parent = src.get("thread_spawn", {}).get("parent_thread_id")
                return dict(
                    host=host,
                    sid=m["id"],
                    cwd=m.get("cwd", ""),
                    sub=sub,
                    parent=parent,
                    roots=m.get("runtime_workspace_roots") or [],
                    project=m.get("project_id"),
                )
            if r.get("sessionId") and r.get("cwd"):
                sub = "subagents" in path.parts
                # Claude sidechains may share their main sessionId.
                parent = path.parent.parent.name if sub else None
                return dict(
                    host=host, sid=r["sessionId"], cwd=r["cwd"], sub=sub, parent=parent
                )
    raise ValueError("missing metadata")


def identify(host, path):
    m = metadata(host, path)
    return m["sid"], m["cwd"], m["sub"]


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def policy():
    return selection.read(HOME)


def allowed(cwd, cfg):
    return not selection.Rules(HOME, cfg).location(cwd)


def allowed_source(host, path, cfg):
    rules = selection.Rules(HOME, cfg)
    m = metadata(host, path)
    if rules.reason(m):
        return False
    if (HOME / "private.sqlite").is_file():
        # Late workspace changes or a denied ancestor can disqualify an
        # otherwise valid main transcript. Only consult the catalogue here.
        with closing(readonly()) as db:
            db.execute("BEGIN")
            scope = db.execute("select value from status where key='scope'").fetchone()
            row = db.execute(
                "select info from sources where path=?", (str(path),)
            ).fetchone()
            if scope != (digest(cfg),):
                raise BlockingIOError("等待本轮范围同步完成")
            if row is None:
                return False
            entry = json.loads(row[0])
            if entry["meta"] != m or any(
                rules.location(root) for root in entry["roots"]
            ):
                return False
    return parents_allowed(rules, m)


def parents_allowed(rules, m):
    if m["host"] == "codex":
        seen = set()
        pending = set(rules.parents.get(m["sid"], ()))
        if m.get("parent"):
            pending.add(m["parent"])
        while pending:
            sid = pending.pop()
            if sid in seen:
                continue
            seen.add(sid)
            pid, cwd, _ = rules.threads.get(sid, (None, None, None))
            if pid in rules.denied or (cwd and rules.location(cwd)):
                return False
            pending.update(rules.parents.get(sid, ()))
    return True


def stamp(path):
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def collect(rules, old=None):
    files = {}
    errors = []
    reasons = {}
    ancestors = collections.defaultdict(set)
    known = set()
    primaries = set()
    sidecars = set()
    for host, path in paths():
        key = str(path)
        try:
            sig = stamp(path)
            cached = (old or {}).get(key)
            m = (
                cached["meta"]
                if cached and cached["stamp"] == sig
                else metadata(host, path)
            )
            if not isinstance(m["sid"], str) or not m["sid"]:
                raise ValueError("invalid id")
            token = host, m["sid"]
            reason = rules.reason(m)
            if reason == "subagent" and host == "claude":
                # A Claude sidechain can reuse the primary's session ID.
                sidecars.add(key)
            elif reason:
                reasons[token] = reason
            elif (
                cached
                and cached["stamp"] == sig
                and any(rules.location(x) for x in cached["roots"])
            ):
                reasons[token] = "mixed_workspace"
            if not m["sub"]:
                primaries.add(token)
            if host == "codex":
                ancestors[token].update(
                    (host, x) for x in rules.parents.get(m["sid"], ())
                )
            if m.get("parent") and m["parent"] != m["sid"]:
                ancestors[token].add((host, m["parent"]))
            known.add(token)
            files[key] = (sig, m, token)
        except READ_ERRORS as e:
            errors.append((digest(key), type(e).__name__))
    for key, (_, m, token) in files.items():
        if key in sidecars and token not in primaries:
            reasons[token] = "subagent"
        if m.get("sub") and not ancestors[token] and token not in primaries:
            reasons[token] = "unresolved_parent"
    children = collections.defaultdict(set)
    for token, parents in ancestors.items():
        for ancestor in parents:
            children[ancestor].add(token)
            if ancestor not in known:
                reasons[token] = "unresolved_parent"
    queue = collections.deque(reasons)
    while queue:
        for child in children[queue.popleft()]:
            if child not in reasons:
                reasons[child] = "excluded_parent"
                queue.append(child)
    return files, reasons, errors, children, sidecars


def inventory():
    cfg = policy() if (HOME / "scope.json").exists() else selection.DEFAULT
    rules = selection.Rules(HOME, cfg)
    files, blocked, errors, _, _ = collect(rules)
    groups = {}
    for _, m, t in files.values():
        root = label(m["cwd"]) if m["cwd"] else "(unknown)"
        g = groups.setdefault((t[0], root), [set(), 0, 0, set()])
        g[0].add(t)
        g[1] += 1
        g[2] += int(m["sub"])
        if t in blocked:
            g[3].add(t)
    return dict(
        workspaces=[
            dict(
                host=k[0],
                root=k[1],
                sessions=len(v[0]),
                files=v[1],
                subagent_files=v[2],
                excluded=len(v[3]),
            )
            for k, v in sorted(groups.items())
        ],
        unresolved=len(errors),
    )


def projects():
    groups = selection.registry()[0]
    cfg = policy() if (HOME / "scope.json").is_file() else selection.DEFAULT
    rules = selection.Rules(HOME, cfg, (groups, {}, {}))
    return [
        dict(
            id=key,
            name=label(group["name"] or ""),
            roots=[label(p) for p in group["roots"]],
            excluded=key in rules.denied,
        )
        for key, group in groups.items()
    ]


def visible(host, row):
    """Extract visible messages and safe tool facts. Never store arguments or output dumps."""
    m = row.get("payload", {}) if host == "codex" else row.get("message", {})
    if not isinstance(m, dict):
        return
    if host == "codex":
        if row.get("type") != "response_item":
            return
        typ = m.get("type")
        if typ in ("function_call", "custom_tool_call"):
            yield "tool", tool_label(m.get("name"))
        elif typ in ("function_call_output", "custom_tool_call_output"):
            result = m.get("output")
            code = (
                re.search(
                    r'(?:exit code|exited with code|exit_code["\s]*:)\s*(-?\d+)',
                    result[:512],
                    re.I,
                )
                if isinstance(result, str)
                else None
            )
            yield "result", "工具回执" + (" exit_code " + code[1] if code else "")
        if typ not in ("message", None):
            return
    elif row.get("type") not in ("user", "assistant") or row.get("isMeta"):
        return
    role = m.get("role")
    if role not in ("user", "assistant"):
        return
    content = m.get("content", "")
    if isinstance(content, list):
        texts = []
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") in ("input_text", "output_text", "text"):
                texts.append(b.get("text", ""))
            if b.get("type") == "tool_use":
                yield "tool", tool_label(b.get("name"))
            if b.get("type") == "tool_result":
                yield "result", "工具报告错误" if b.get("is_error") else "工具回执"
        content = "\n".join(texts)
    if not isinstance(content, str):
        return
    if content.lstrip().startswith(
        (
            "# AGENTS.md instructions",
            "<environment_context>",
            "<system-reminder>",
            "<permissions instructions>",
        )
    ):
        return
    content = INJECTED.sub("", content).strip()
    if content:
        yield role, scrub(content)


def tool_label(value):
    return "工具 " + (
        scrub(value)
        if isinstance(value, str) and re.fullmatch(r"[.\w:-]{1,128}", value)
        else "unknown"
    )


def database():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(HOME / "private.sqlite", timeout=12)
    db.execute("PRAGMA secure_delete=on")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA cache_size=-32768")
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        # Old caches contain derivable data only. Retire the prior index atomically.
        db.executescript("""
        BEGIN IMMEDIATE;
        DROP TABLE IF EXISTS files;
        DROP TABLE IF EXISTS chunks;
        CREATE TABLE sources(path TEXT PRIMARY KEY, info TEXT NOT NULL);
        CREATE TABLE records(id INTEGER PRIMARY KEY,path TEXT,lineno INTEGER,role TEXT,body TEXT);
        CREATE INDEX by_file ON records(path);
        CREATE VIRTUAL TABLE docs USING fts5(body,content='records',content_rowid='id',tokenize='trigram');
        CREATE TRIGGER insert_record AFTER INSERT ON records BEGIN
          INSERT INTO docs(rowid,body) VALUES(new.id,new.body);
        END;
        CREATE TRIGGER delete_record AFTER DELETE ON records BEGIN
          INSERT INTO docs(docs,rowid,body) VALUES('delete',old.id,old.body);
        END;
        CREATE TABLE status(key TEXT PRIMARY KEY,value TEXT);
        PRAGMA user_version=4;
        COMMIT;
        """)
    if db.execute("PRAGMA user_version").fetchone()[0] != 4:
        raise ValueError("不兼容的索引版本")
    if (
        sqlite3.sqlite_version_info >= (3, 42)
        and not db.execute(
            "select 1 from docs_config where k='secure-delete' and v=1"
        ).fetchone()
    ):
        db.execute("insert into docs(docs,rank) values('secure-delete',1)")
        db.commit()
    return db


def prefix(f, size):
    h = hashlib.sha256()
    while size:
        block = f.read(min(1024 * 1024, size))
        if not block:
            raise ValueError("truncated")
        h.update(block)
        size -= len(block)
    return h


class Mixed(ValueError):
    pass


def ingest(db, path, sig, m, previous, rules):
    host = m["host"]
    raw = Path(path)
    plain = raw.suffix != ".zst"
    seen = set()
    n = pos = 0
    appended = False
    h = hashlib.sha256()
    with binary(raw) as f:
        if (
            plain
            and previous
            and previous["meta"] == m
            and sig[:2] == previous["stamp"][:2]
            and sig[2] > previous["stamp"][2]
            and previous["parser"] == PARSER
        ):
            h = prefix(f, previous["offset"])
            if h.hexdigest() == previous["checksum"] and previous.get("newline", True):
                pos = previous["offset"]
                n = previous["lines"]
                appended = True
                seen.update(previous["roots"])
            else:
                f.seek(0)
                h = hashlib.sha256()
        if not appended and previous:
            db.execute("delete from records where path=?", (path,))
        if any(rules.location(x) for x in seen):
            raise Mixed()
        newline = True
        while not plain or pos < sig[2]:
            line = f.readline(min(LIMIT + 1, sig[2] - pos) if plain else LIMIT + 1)
            if not line:
                break
            if len(line) > LIMIT:
                raise ValueError("line too long")
            r = json.loads(line)
            newline = line.endswith(b"\n")
            n += 1
            pos += len(line)
            h.update(line)
            payload = r.get("payload")
            cwd = r.get("cwd") or (
                payload.get("cwd") if isinstance(payload, dict) else None
            )
            if cwd and cwd not in seen:
                if rules.location(cwd):
                    raise Mixed()
                seen.add(cwd)
            for role, text in visible(host, r):
                db.execute(
                    "insert into records(path,lineno,role,body) values(?,?,?,?)",
                    (path, n, role, text),
                )
        after = stamp(raw)
        if after != sig:
            # A live writer can extend the file. Only commit the verified prefix.
            if not plain or after[:2] != sig[:2] or after[2] <= sig[2] or pos != sig[2]:
                raise BlockingIOError("changed while reading")
            f.seek(0)
            if prefix(f, pos).digest() != h.digest():
                raise BlockingIOError("rewritten while reading")
    info = dict(
        parser=PARSER,
        meta=m,
        stamp=sig,
        lines=n,
        offset=pos,
        checksum=h.hexdigest(),
        roots=sorted(seen),
        newline=newline,
    )
    db.execute("insert or replace into sources values(?,?)", (path, json.dumps(info)))
    return appended


def forget(db, path):
    db.execute("delete from records where path=?", (path,))
    db.execute("delete from sources where path=?", (path,))


def sync():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (HOME / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with closing(database()) as db:
            return refresh(db)


def refresh(db):
    begin = time.time()
    cfg = policy()
    rules = selection.Rules(HOME, cfg)
    old = {
        path: json.loads(info)
        for path, info in db.execute("select path,info from sources")
    }
    files, blocked, errors, children, sidecars = collect(rules, old)
    stats = dict(indexed=0, appended=0, unchanged=0, excluded=0, removed=0, failed=0)
    failed = set()
    by_id = collections.defaultdict(list)
    for key, (_, _, token) in files.items():
        by_id[token].append(key)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for key in old.keys() - files.keys():
            forget(db, key)
            stats["removed"] += 1
        for key, (sig, m, token) in files.items():
            if token in blocked or key in sidecars:
                if key in old:
                    forget(db, key)
                continue
            prev = old.get(key)
            if (
                prev
                and prev["stamp"] == sig
                and prev["parser"] == PARSER
                and not any(rules.location(x) for x in prev["roots"])
            ):
                stats["unchanged"] += 1
                continue
            try:
                db.execute("SAVEPOINT one_file")
                appended = ingest(db, key, sig, m, prev, rules)
                db.execute("RELEASE one_file")
                stats["indexed"] += 1
                stats["appended"] += int(appended)
            except READ_ERRORS as exc:
                db.execute("ROLLBACK TO one_file")
                db.execute("RELEASE one_file")
                if isinstance(exc, Mixed):
                    blocked[token] = "mixed_workspace"
                else:
                    errors.append((digest(key), type(exc).__name__))
                    failed.add(token)
                forget(db, key)
        queue = collections.deque(set(blocked) | failed)
        while queue:
            t = queue.popleft()
            for child in children[t]:
                if child not in blocked and child not in failed:
                    blocked[child] = "excluded_parent"
                    queue.append(child)
        for t in set(blocked) | failed:
            for key in by_id[t]:
                if (
                    key not in old
                    or t in failed
                    or blocked.get(t) in ("mixed_workspace", "excluded_parent")
                ):
                    forget(db, key)
        stats["failed"] = len(errors)
        stats["excluded"] = sum(
            1 for k, (_, _, t) in files.items() if t in blocked or k in sidecars
        )
        covered = set(by_id) - set(blocked) - failed
        missing = set(rules.threads) - {sid for host, sid in by_id if host == "codex"}
        stats.update(
            files=len(files),
            sessions=len(by_id),
            covered=len(covered),
            excluded_sessions=len(blocked),
            failed_sessions=len(failed),
            reasons=dict(collections.Counter(blocked.values())),
            providers=dict(collections.Counter(t[0] for t in covered)),
            subagent_files=sum(
                m["sub"]
                for k, (_, m, t) in files.items()
                if t in covered and k not in sidecars
            ),
            duplicate_files=len(files) - len(by_id),
            stored_files=db.execute("select count(*) from sources").fetchone()[0],
            compressed=sum(
                k.endswith(".zst")
                for k, (_, m, t) in files.items()
                if t in covered and k not in sidecars
            ),
            archived=sum(
                bool(rules.threads.get(sid, (None, None, False))[2])
                for h, sid in covered
                if h == "codex"
            ),
            registry_unmatched=len(missing),
            records=db.execute("select count(*) from records").fetchone()[0],
            errors=errors[:20],
            completed=time.time(),
            seconds=round(time.time() - begin, 2),
        )
        if cfg != policy():
            raise ValueError("范围已变更，请重新同步")
        for k, v in [("scope", digest(cfg)), ("report", json.dumps(stats))]:
            db.execute("insert or replace into status values(?,?)", (k, v))
    return stats


def readonly():
    return sqlite3.connect(
        (HOME / "private.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )


def report():
    with closing(readonly()) as db:
        data = dict(db.execute("select key,value from status"))
        if "report" not in data:
            return dict(status="building")
        return dict(
            json.loads(data["report"]), scope_current=data["scope"] == digest(policy())
        )


def search(q):
    cfg = policy()
    if not q.strip():
        raise ValueError("查询不能为空")
    rules = selection.Rules(HOME, cfg)
    results = []
    seen = set()
    with closing(readonly()) as db:
        db.execute("BEGIN")
        if db.execute("select value from status where key='scope'").fetchone() != (
            digest(cfg),
        ):
            return []
        if len(q) >= 3:
            sql = "select info,lineno,role,records.body,path from docs join records on records.id=docs.rowid join sources using(path) where docs match ? order by rank"
            arg = '"' + q.replace('"', '""') + '"'
        else:
            sql = "select info,lineno,role,body,path from records join sources using(path) where instr(body,?)>0"
            arg = q
        for info, n, role, text, path in db.execute(sql, (arg,)):
            entry = json.loads(info)
            m = entry["meta"]
            key = (m["host"], m["sid"], n, role, text)
            if (
                key in seen
                or rules.reason(m)
                or any(rules.location(x) for x in entry["roots"])
                or not parents_allowed(rules, m)
            ):
                continue
            try:
                current = stamp(Path(path))
            except OSError:
                continue
            if (
                Path(path).is_symlink()
                or current[:2] != entry["stamp"][:2]
                or current[2] < entry["stamp"][2]
            ):
                continue
            if current[2] == entry["stamp"][2] and current != entry["stamp"]:
                continue
            seen.add(key)
            start = max(0, text.lower().find(q.lower()) - 70)
            results.append(
                dict(
                    host=m["host"],
                    id=m["sid"],
                    root=scrub(m["cwd"]),
                    line=n,
                    role=role,
                    excerpt=text[start : start + 220],
                )
            )
            if len(results) == 10:
                break
    return results if cfg == policy() else []
