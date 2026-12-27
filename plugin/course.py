"""Teacher-reviewed source selection. Resolve only explicitly selected records."""

import hashlib
import json
import re
import time
from itertools import islice
from pathlib import Path

import archive
from desktop import require
from selection import atomic
from setup_feishu import HOME, call

FILE = HOME / "course.json"
STAMP = HOME / "approval"
UNTIL_REVOKED = "until_revoked"


def current(c):
    expiry = c["expires"]
    return expiry == UNTIL_REVOKED or (
        type(expiry) in (int, float) and expiry > time.time()
    )


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def clean(text):
    return archive.scrub(text) == text and not re.search(
        r"(?i)(?:https?://|/Users/|/home/|\b(?:om|ou|oc|cli)_[a-z0-9]{6,}|@|<at\b|-----BEGIN|\x00)",
        text,
    )


def extract(source):
    kind = source["kind"]
    if kind == "feishu":
        token = source["token"]
        require(re.fullmatch("[a-zA-Z0-9]+", token), "无效文档标识")
        data = call(
            "docs", "+fetch", "--doc", token, "--doc-format", "markdown", "--as", "bot"
        )["data"]
        lines = data["document"]["content"].splitlines()
        require(not data.get("has_more"), "云文档未完整返回")
    else:
        p = Path(source["path"]).expanduser()
        require(
            p.is_absolute()
            and p.resolve() == p
            and p.is_file()
            and not p.is_relative_to(HOME),
            "来源路径不可用",
        )
        if kind in ("codex", "claude"):
            require(
                any(
                    h == kind and p.is_relative_to(d.resolve())
                    for h, d in archive.sources()
                ),
                "会话来源不匹配",
            )
            sid, cwd, sub = archive.identify(kind, p)
            require(
                sid == source["session"]
                and cwd == source["workspace"]
                and cwd
                and not sub,
                "主会话身份不匹配",
            )
            if (archive.HOME / "scope.json").exists():
                require(
                    archive.allowed_source(kind, p, archive.policy()), "该目录已被排除"
                )
            with archive.reader(p) as f:
                r = json.loads(
                    next(islice(f, source["line"] - 1, source["line"]), "null")
                )
            require(r and (r.get("cwd") or cwd) == cwd, "该轮不可用")
            if kind == "codex":
                require(
                    r.get("type") == "response_item"
                    and r["payload"].get("type") == "message",
                    "只允许公开可见消息",
                )
                msg = r["payload"]
            else:
                require(r.get("sessionId") == sid, "会话不一致")
                msg = r["message"]
            require(msg["role"] in ("user", "assistant"), "禁止系统或工具消息")
            body = msg["content"]
            if isinstance(body, list):
                body = "\n".join(
                    v["text"]
                    for v in body
                    if v["type"] in ("text", "input_text", "output_text")
                )
            require(
                not body.lstrip().startswith(
                    ("# AGENTS.md", "<environment_context>", "<system-reminder>")
                ),
                "禁止上下文注入",
            )
            lines = body.splitlines()
        else:
            require(
                kind == "document"
                and p.suffix.lower() in (".md", ".txt")
                and p.stat().st_size <= 10000000,
                "仅支持 Markdown 和文本",
            )
            lines = p.read_text().splitlines()
    a, b = source["range"]
    require(1 <= a <= b <= len(lines), "片段范围越界")
    text = "\n".join(lines[a - 1 : b]).strip()
    require(
        0 < len(text) <= 2400
        and clean(text)
        and 0 < len(source["title"]) <= 60
        and clean(source["title"]),
        "需要先脱敏或缩短材料",
    )
    return dict(title=source["title"], kind=kind, text=text)


def snapshot(*, until_revoked=False):
    c = json.loads(FILE.read_text())
    if until_revoked:
        c["expires"] = UNTIL_REVOKED
    require(current(c) and c["sources"] and c["users"], "课程过期或为空")
    require(
        len(c["sources"]) <= 1000 and len(set(c["users"])) == len(c["users"]),
        "课程配置无效",
    )
    docs = [extract(s) for s in c["sources"]]
    return c, docs, digest([c, docs])


def release(expected=None, *, until_revoked=False):
    c, docs, version = snapshot(until_revoked=until_revoked)
    if expected:
        require(version == expected, "材料或授权已变化，请重新审阅")
        if until_revoked:
            atomic(FILE, c)
        STAMP.write_text(version)
    else:
        print(
            json.dumps(
                dict(
                    group=c["chat"],
                    audience=c["users"],
                    expires=c["expires"],
                    materials=docs,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
        print("核实允许向模型和该群提供以上资料后执行 approve --digest", version)
    return version


def approved():
    c, docs, ver = snapshot()
    require(STAMP.read_text() == ver, "材料或群授权变更，请重新审阅")
    return c, docs, ver


def terms(text):
    out = set()
    for w in re.findall("[a-z0-9_]+|[一-鿿]+", text.lower()):
        if len(w) < 2:
            continue
        if w.isascii():
            out.add(w)
        else:
            out.update(w[i : i + 2] for i in range(len(w) - 1))
    return out - {
        "怎么",
        "什么",
        "如何",
        "可以",
        "是否",
        "一下",
        "需要",
        "哪些",
        "这个",
        "还是",
        "为什么",
    }


def retrieve(question, docs):
    query = terms(question)
    hits = []
    for i, d in enumerate(docs, 1):
        score = len(query & terms(d["title"] + " " + d["text"]))
        if score:
            hits.append((score, i, d))
    return [dict(id=i, **d) for score, i, d in sorted(hits, reverse=True)[:6]]


def render(result, evidence):
    refs = result["refs"]
    answer = result["answer"].strip()
    require(isinstance(refs, list), "无效引用")
    if not refs:
        return "当前课程没有足够依据，请补充具体问题或请教师确认。"
    items = {x["id"]: x["title"] for x in evidence}
    require(all(type(i) == int and i in items for i in refs), "引用不在本次材料中")
    require(0 < len(answer) <= 1200 and clean(answer), "回答未通过外发检查")
    return answer + "\n\n依据：" + "、".join(dict.fromkeys(items[i] for i in refs))


def add(kind, title, span, path=None, session=None, line=None, token=None):
    c = json.loads(FILE.read_text())
    require(title and span and kind, "需要指定来源类型、教学标题和行范围")
    source = dict(kind=kind, title=title, range=list(map(int, span.split("-"))))
    require(len(source["range"]) == 2, "使用起始行-结束行")
    if kind in ("claude", "codex"):
        require(session and line and line > 0, "请提供会话 ID 和消息行")
        paths = set()
        for h, p in archive.paths():
            if h != kind:
                continue
            try:
                sid, cwd, sub = archive.identify(h, p)
            except Exception:
                continue
            if sid == session and not sub:
                paths.add((p.resolve(), cwd))
        require(len(paths) == 1, "未找到唯一主会话")
        p, cwd = paths.pop()
        source.update(session=session, line=line, path=str(p), workspace=cwd)
    elif kind == "document":
        require(path is not None, "请指定文档")
        source["path"] = str(path.expanduser().resolve())
    else:
        require(kind == "feishu" and token, "请指定飞书文档标识")
        source["token"] = token
    extract(source)
    require(source not in c["sources"], "材料重复")
    c["sources"].append(source)
    temp = FILE.with_suffix(".new")
    temp.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    temp.replace(FILE)
    return dict(count=len(c["sources"]), status="review_required")
