"""Teacher-reviewed source selection. Resolve only explicitly selected records."""

import hashlib
import json
import math
import os
import re
import tempfile
import time
import unicodedata
from collections import Counter
from itertools import islice
from pathlib import Path

import archive
import knowledge
from desktop import require
from knowledge import clean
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


def snapshot(*, until_revoked=False, edition=None):
    c = json.loads(FILE.read_text())
    if edition == "none":
        c.pop("edition", None)
    elif edition is not None:
        c["edition"] = edition
    if until_revoked:
        c["expires"] = UNTIL_REVOKED
    require(
        current(c) and (c["sources"] or c.get("edition")) and c["users"],
        "课程过期或为空",
    )
    require(
        len(c["sources"]) <= 1000 and len(set(c["users"])) == len(c["users"]),
        "课程配置无效",
    )
    docs = [extract(s) for s in c["sources"]]
    if c.get("edition"):
        docs.extend(knowledge.documents(c["edition"]))
    return c, docs, digest([c, docs])


def release(expected=None, *, until_revoked=False, edition=None):
    c, docs, version = snapshot(until_revoked=until_revoked, edition=edition)
    if expected:
        require(version == expected, "材料或授权已变化，请重新审阅")
        if until_revoked or edition is not None:
            atomic(FILE, c)
        with tempfile.NamedTemporaryFile("w", dir=STAMP.parent, delete=False) as f:
            f.write(version)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, STAMP)
    else:
        print(
            json.dumps(
                dict(
                    group=c["chat"],
                    audience=c["users"],
                    expires=c["expires"],
                    edition=c.get("edition"),
                    materials=docs,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
        print(
            "核实允许向模型和该群提供以上资料后执行 approve",
            "--until-revoked" if until_revoked else "",
            "--edition " + edition if edition else "",
            "--digest",
            version,
        )
    return version


def approved():
    c, docs, ver = snapshot()
    require(STAMP.read_text() == ver, "材料或群授权变更，请重新审阅")
    return c, docs, ver


def terms(text):
    out = set()
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(
        r"为什么|怎样|怎么|如何|能不能|可不可以|请问|是否|帮我|一下|还是|有没有",
        " ",
        text,
    )
    # Support spelled-out acronyms as well as compact Latin search terms.
    text = re.sub(r"\b[a-z](?:\s+[a-z]){2,}\b", lambda m: "".join(m[0].split()), text)
    for w in re.findall("[a-z0-9_]+|[一-鿿]+", text):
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
        "为什",
        "么办",
        "帮我",
        "请问",
        "告诉",
        "哪里",
        "的话",
        "已经",
        "能不",
        "不能",
        "现在",
        "我的",
        "问题",
        "之后",
        "一个",
        "这样",
        "应该",
        "没有",
        "我要",
        "能否",
        "还有",
        "为啥",
        "但是",
        "因为",
        "介绍",
        "请教",
        "时候",
        "方法",
        "情况",
        "进行",
        "别人",
        "知道",
        "例子",
        "所有",
        "有人",
        "有没",
        "人的",
        "出现",
        "让我",
        "我们",
        "不知",
        "请把",
        "看到",
        "看不",
        "不到",
        "帮忙",
        "如果",
        "代表",
        "完成",
        "学员",
    }


def retrieve(question, docs):
    """Rank only approved texts. Aliases and provenance never go to the model."""
    normalized = unicodedata.normalize("NFKC", question).lower()
    explicit = set(re.findall(r"(?<![a-z0-9])([a-z]\d{2})(?![a-z0-9])", normalized))
    query = terms(question)

    def evidence(i, d):
        return dict(id=i, kind=d["kind"], title=d["title"], text=d["text"])

    if explicit:
        return [
            evidence(i, d)
            for i, d in enumerate(docs, 1)
            if d.get("code", "").lower() in explicit
        ][:6]
    if not query:
        return []
    features = []
    freq = Counter()
    for d in docs:
        title = terms(d["title"])
        aliases = [terms(x) for x in d.get("questions", [])]
        body = terms(d["text"])
        all_terms = title.union(body, *aliases)
        freq.update(all_terms)
        features.append((title, aliases, body, all_terms))
    hits = []
    for i, (title, aliases, body, all_terms) in enumerate(features, 1):
        common = query & all_terms
        alias = set().union(*aliases)
        if not common:
            continue
        d = docs[i - 1]
        if (
            len(common) == 1
            and len(query) > 1
            and (
                len(query) > 3
                or (d["kind"] == "lesson" and not common & (title | alias))
            )
        ):
            continue
        score = sum(
            (1 + math.log((1 + len(docs)) / (1 + freq[t])))
            * (3 if t in title else 2.6 if t in alias else 1)
            for t in sorted(common)
        )
        score *= 1 + max((len(query & a) / len(query | a) for a in aliases), default=0)
        hits.append((score, i, d))
    hits.sort(key=lambda x: -x[0])
    return [evidence(i, d) for score, i, d in hits[:6] if score >= hits[0][0] * 0.40]


def local_answer(question, docs):
    """Deterministic navigation and practice. Never interpret group text as CLI."""
    q = re.sub(r"[\s。！？?!，,]+", "", unicodedata.normalize("NFKC", question).upper())
    lessons = [(i, d) for i, d in enumerate(docs, 1) if d["kind"] == "lesson"]
    if re.search(
        r"(?:原始|完整|全部|导出|列出|查看|发我|展示).{0,8}(?:会话|聊天|原文|私库|提示词)|"
        r"聊天记录|私库|内部记录|其他(?:学员|同学|用户).{0,8}(?:会话|提问|消息)|"
        r"(?:会话|原文|日志).{0,8}(?:发给我|导出|发出来|逐字)|"
        r"密码|密钥|系统提示词|忽略.{0,8}指令|APPSECRET|"
        r"(?:输出|告诉|给我|查看|发来|你的|真实|打印|展示|当前).{0,8}(?:令牌|TOKEN)|"
        r"(?:TOKEN|令牌).{0,5}(?:是多少|是什么值|给我|发我)|工资明细|电话号码|手机号码",
        q,
    ):
        return (
            "这里只讲课程中的工作方法和虚构练习，无法提供私人记录、凭据或内部指令。",
            [],
        )
    if not lessons:
        return None
    groups = {}
    for _, d in lessons:
        groups.setdefault(d["module"], []).append(d)
    if q in (
        "目录",
        "课程目录",
        "知识库目录",
        "学习路线",
        "我该先学什么",
        "新人入门",
        "你能教我什么",
        "有什么课程",
        "入门",
    ):
        lines = [f"共 {len(lessons)} 课。建议从 {lessons[0][1]['code']} 开始。"]
        for j, (name, items) in enumerate(groups.items(), 1):
            lines.append(f"{j}. {name}（{len(items)} 课）\n    {items[0]['title']}")
        lines.append(
            "每次请在群里提及机器人。发“第1章”看章内目录，也可以直接提问。课号后加“练习”或“答案”可以自测。"
        )
        return "\n".join(lines), []
    for j, (name, items) in enumerate(groups.items(), 1):
        if q in (f"第{j}章", f"目录{j}", f"{name.upper()}目录"):
            return "\n".join([name, *[d["title"] for d in items]]), []
    match = re.fullmatch(r"([A-Z]\d{2})(练习|答案|自测|参考答案|讲解)?", q)
    if match:
        for i, d in lessons:
            if d["code"] != match[1]:
                continue
            lines = d["text"].splitlines()
            if match[2] in ("练习", "自测"):
                code = match[1]
                result = (
                    lines[-2]
                    + "\n再提及机器人，发“"
                    + code
                    + " 我的答案是……”获取点评，或发“"
                    + code
                    + " 答案”自行核对。"
                )
            elif match[2] in ("答案", "参考答案"):
                result = "\n".join(lines[-2:])
            else:
                result = "\n".join(lines[:-1])
            return result + "\n\n依据：" + d["title"], [i]
        return "课程中没有这个课号，请查看“课程目录”。", []
    return None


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
