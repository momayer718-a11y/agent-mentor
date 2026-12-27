"""Local evidence discovery. No network calls and no model access to transcripts."""

import json
import re
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import archive
import selection
from desktop import require

# Labels help a teacher find decisions. They never confer authority on a message.
SIGNALS = {
    "correction": r"改成|改为|更正|纠正|修正|遗漏|不对|不应该|不符合|不能只|重新|之前|原来|误判|补充|保留",
    "condition": r"仅限|只处理|不要|只在|禁止|不能|前提|条件|范围|授权|除外|只读|不得|仅当|排除",
    "exception": r"失败|超时|异常|未完成|冲突|不一致|错误|缺失|中止|拒绝|过期|阻断|未生成|failed|error|timeout",
    "method": r"建议|步骤|首先|判断|依据|口径|应该|必须|需要|分别|区分|规则|再按|先看|先查|对比|如果|原则|流程",
    "check": r"核实|核对|核验|校验|验证|回读|读回|复核|确认|测试通过|对齐|查重|检查|对账|通过|比对|verified",
    "result": r"已完成|已处理|已更新|已生成|已写|已同步|已修|已按|实际|最终|结果|成功|完成了|结论|synced",
    "empty": r"队列为空|无待同步|没有待同步|no[ -]op\b|no pending|(?:queue|pending).*?empty|synced:?\s*0\b",
}
PATTERNS = {
    name: re.compile(pattern, re.IGNORECASE) for name, pattern in SIGNALS.items()
}
META = re.compile(
    r"(?i)^(?:# AGENTS\.md|<[^>]+>|::|Automation(?: ID)?:|You are (?:a|an) |"
    r'\{\s*"(?:risk|outcome|rationale|assessment|user_authorization)|'
    r'(?:系统|开发者)指令)|"(?:outcome|user_authorization)"\s*:'
)
PROTECTED = re.compile(
    r"(?i)https?://\S+|(?:[\w.+-]+@[\w.-]+)|(?:^|\s)(?:~?/|[a-z]:\\)\S+|"
    r"[\w-]{20,}|\d{5,}|(?:om|ou|oc|cli|app|tbl|rec)_[a-z0-9_-]+|"
    r"\[[^\]]{0,80}\]\([^)]+\)|<[^>]+>|[^\s]*\[已遮盖\]\S*",
    re.ASCII,
)


def key(value):
    return archive.digest(value)[:24]


def session(meta):
    return key([meta["host"], meta["sid"]])


def reference(meta, line, role, body):
    return key([meta, line, role, body])


def sentences(body):
    # This output stays on the teacher side, including for an approved lesson.
    text = re.sub(r"(?s)\x60\x60\x60.*?(?:\x60\x60\x60|\Z)", "", body)
    for raw in re.split(r"[\n。！？；]", text):
        s = raw.strip(" #-*\t>|")
        if len(s) < 6 or META.search(s) or s.startswith(("{", "[{")):
            continue
        yield s


def signals(role, body):
    if META.search(body.lstrip()) or len(body) > 64000:
        return []
    snippet = "\n".join(sentences(body))
    if not snippet:
        return []
    tags = [k for k, pattern in PATTERNS.items() if pattern.search(snippet)]
    if role == "user":
        tags.append("question")
    return tags or ["context"]


def excerpt(body, label):
    pattern = PATTERNS.get(label)
    for sentence in sentences(body):
        if not pattern or pattern.search(sentence):
            text = PROTECTED.sub("…", archive.scrub(sentence))
            return text[:160]
    return ""


def location(folder, ident):
    require(
        isinstance(ident, str) and re.fullmatch("[0-9a-f]{64}", ident), "版本摘要无效"
    )
    return archive.HOME / "knowledge" / folder / (ident + ".json")


def store(folder, data):
    ident = archive.digest(data)
    selection.atomic(location(folder, ident), data)
    return ident


def load(folder, ident):
    data = json.loads(location(folder, ident).read_text())
    require(archive.digest(data) == ident, "本机知识库版本校验失败")
    return data


def source_ok(path, entry, rules):
    m = entry["meta"]
    require(
        not rules.reason(m)
        and not any(rules.location(x) for x in entry["roots"])
        and archive.parents_allowed(rules, m)
        and entry["parser"] == archive.PARSER,
        "来源范围或解析版本已变更",
    )
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.resolve() != p:
        raise BlockingIOError("等待核实来源位置")
    now, old = archive.stamp(p), entry["stamp"]
    if now == old:
        return
    if p.suffix != ".zst" and now[:2] == old[:2] and now[2] > old[2]:
        # While a live thread grows we can still use the unchanged indexed prefix.
        with p.open("rb") as f:
            if archive.prefix(f, entry["offset"]).hexdigest() == entry["checksum"]:
                return
    raise BlockingIOError("来源已变化，请等待私库同步")


def catalogue(db, scope):
    db.execute("begin")
    cfg = archive.policy()
    require(archive.digest(cfg) == scope, "教学依据范围已变化，请重新整理")
    status = dict(db.execute("select key,value from status"))
    if status.get("scope") != scope:
        raise BlockingIOError("请先完成当前范围的私库同步")
    rules = selection.Rules(archive.HOME, cfg)
    for path, raw in db.execute("select path,info from sources order by path"):
        entry = json.loads(raw)
        yield path, entry, rules
    require(archive.digest(archive.policy()) == scope, "核对期间范围变化")


def scan(bounds=None):
    """Freeze just identifiers and signals, not another copy of the conversations."""
    scope = archive.digest(archive.policy())
    if bounds is not None:
        require(bounds["scope"] == scope, "指定的会话范围已变化")
    groups = {}
    masked = {}
    file_count = ignored = duplicates = messages = 0
    seen = set()
    families = Counter()
    with closing(archive.readonly()) as db:
        for path, entry, rules in catalogue(db, scope):
            if bounds is not None and path not in bounds["files"]:
                continue
            source_ok(path, entry, rules)
            m = entry["meta"]
            limit = entry["lines"]
            if bounds is not None:
                pinned = bounds["files"][path]
                require(
                    pinned["meta"] == m and 0 <= pinned["max"] <= limit,
                    "会话身份或行范围已改变",
                )
                limit = pinned["max"]
            file_count += 1
            sid = session(m)
            item = groups.setdefault(
                sid,
                dict(
                    host=m["host"],
                    workspace=key(m["cwd"]),
                    sub=bool(m["sub"]),
                    files=0,
                    messages=0,
                    anchors=[],
                ),
            )
            item["files"] += 1
            item["sub"] |= bool(m["sub"])
            for line, role, body in db.execute(
                "select lineno,role,body from records where path=? and role in ('user','assistant') and lineno <= ? order by lineno",
                (path, limit),
            ):
                ref = reference(m, line, role, body)
                if ref in seen:
                    duplicates += 1
                    continue
                seen.add(ref)
                messages += 1
                item["messages"] += 1
                labels = signals(role, body)
                if not labels:
                    ignored += 1
                    masked[ref] = [sid, dict(line=line, role=role)]
                    continue
                # Collapse repeated messages for ranking without losing their provenance.
                family = key(re.sub(r"\s+|\d+|https?://\S+", "", body.lower()))
                families[family] += 1
                item["anchors"].append(
                    dict(ref=ref, line=line, role=role, labels=labels, family=family)
                )
    require(groups, "私库没有来源")
    require(
        bounds is None or file_count == len(bounds["files"]), "指定范围内有未核实的会话"
    )
    counts = Counter()
    for group in groups.values():
        anchors = group["anchors"]
        tags = {x for a in anchors for x in a["labels"]}
        if not anchors:
            reason = "filtered" if group["messages"] else "empty"
        elif all(a["role"] == "user" for a in anchors):
            reason = "question_only"
        elif "empty" in tags and len(anchors) <= 12:
            reason = "routine"
        else:
            reason = "candidate"
        group["category"] = reason
        counts[reason] += 1
    summary = dict(
        sessions=len(groups),
        branches=sum(g["sub"] for g in groups.values()),
        workspaces=len({g["workspace"] for g in groups.values()}),
        files=file_count,
        messages=messages,
        duplicate_rows=duplicates,
        filtered_rows=ignored,
        anchors=messages - ignored,
        repeated=sum(families.values()) - len(families),
        categories=dict(counts),
    )
    batch = store(
        "batches",
        dict(schema=1, scope=scope, sessions=groups, masked=masked, summary=summary),
    )
    return dict(batch=batch, **summary)


def batch_data(batch):
    data = load("batches", batch)
    require(data["scope"] == archive.digest(archive.policy()), "整理范围已变化")
    return data


def anchors(data):
    for sid, group in data["sessions"].items():
        for a in group["anchors"]:
            yield a["ref"], (sid, a)


def resolve(scope, wanted, *, detail=False, check_body=None):
    """Resolve pinned references in one read transaction. The listener gets no text."""
    by_session = defaultdict(set)
    for ref, (sid, a) in wanted.items():
        by_session[sid].add(a["line"])
    found = {}
    with closing(archive.readonly()) as db:
        for path, entry, rules in catalogue(db, scope):
            meta = entry["meta"]
            sid = session(meta)
            if sid not in by_session:
                continue
            source_ok(path, entry, rules)
            sql = "select lineno, role, body from records where path=? and role in ('user','assistant')"
            args = [path]
            if not check_body and len(by_session[sid]) < 900:
                sql += " and lineno in (" + ",".join("?" for _ in by_session[sid]) + ")"
                args.extend(by_session[sid])
            for line, role, body in db.execute(sql, args):
                if line not in by_session.get(sid, ()):
                    continue
                ref = reference(meta, line, role, body)
                if ref in wanted and ref not in found:
                    if check_body:
                        check_body(body)
                    found[ref] = (meta, body) if detail else True
    require(found.keys() == wanted.keys(), "教学证据缺失或发生改写，请复核对应版本")
    return found


def report(batch):
    data = batch_data(batch)
    return dict(
        summary=data["summary"],
        sessions=[
            dict(
                session=sid,
                **{k: v for k, v in group.items() if k != "anchors"},
                signals=dict(Counter(x for a in group["anchors"] for x in a["labels"])),
            )
            for sid, group in data["sessions"].items()
        ],
    )


def inspect(batch, sid):
    """Group evidence by request, then extract the problem, corrections and checks."""
    data = batch_data(batch)
    group = data["sessions"].get(sid)
    require(group, "请从 knowledge report 选择会话")
    wanted = {a["ref"]: (sid, a) for a in group["anchors"]}
    raw = resolve(data["scope"], wanted, detail=True)
    episodes = []
    seen = set()
    for ref, (_, a) in wanted.items():
        if a["family"] in seen:
            continue
        seen.add(a["family"])
        if not episodes or a["role"] == "user":
            episodes.append(dict(signals=[], _labels=set()))
        episode = episodes[-1]
        episode["_labels"].update(a["labels"])
        episode["signals"].append(
            dict(
                ref=ref,
                line=a["line"],
                role=a["role"],
                clues={label: excerpt(raw[ref][1], label) for label in a["labels"]},
            )
        )
    for ep in episodes:
        tags = ep.pop("_labels")
        ep["priority"] = sum(
            x in tags
            for x in ("correction", "check", "exception", "method", "condition")
        )
    episodes.sort(key=lambda ep: -ep["priority"])
    return dict(
        session=sid, category=group["category"], branch=group["sub"], episodes=episodes
    )


def find(batch, query):
    """Teacher-only search inside an immutable batch, never newer live messages."""
    words = list(dict.fromkeys((query or "").casefold().split()))
    require(
        1 <= len(words) <= 8 and all(2 <= len(w) <= 48 for w in words),
        "请填写一至八个关键词，每个词至少两个字符",
    )
    data = batch_data(batch)
    wanted = dict(anchors(data))
    records = resolve(data["scope"], wanted, detail=True)
    ranked = []
    for ref, (sid, a) in wanted.items():
        body = records[ref][1].casefold()
        matches = [w for w in words if w in body]
        if not matches:
            continue
        labels = set(a["labels"])
        priority = len(
            labels
            & {"correction", "exception", "condition", "method", "check", "result"}
        )
        score = (len(matches), not data["sessions"][sid]["sub"], priority, a["line"])
        ranked.append((score, sid, ref, a, matches))
    seen = set()
    results = []
    for _, sid, ref, a, matches in sorted(ranked, reverse=True):
        if a["family"] in seen:
            continue
        body = records[ref][1]
        clue = next(
            (s for s in sentences(body) if any(w in s.casefold() for w in matches)), ""
        )
        if not clue:
            continue
        seen.add(a["family"])
        results.append(
            dict(
                session=sid,
                branch=data["sessions"][sid]["sub"],
                ref=ref,
                role=a["role"],
                line=a["line"],
                labels=a["labels"],
                clue=PROTECTED.sub("…", archive.scrub(clue[:480]))[:160],
            )
        )
        if len(results) == 12:
            break
    return dict(matches=len(ranked), examples=results)
