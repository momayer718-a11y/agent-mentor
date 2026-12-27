"""Compile teacher-authored, evidence-backed lessons into a separate classroom library."""

import json
import re
import unicodedata
from collections import Counter

import archive
import distill
from desktop import require


def clean(text):
    return archive.scrub(text) == text and not re.search(
        r"(?i)(?:https?://|/Users/|/home/|/private/|~/|"
        r"\b(?:om|ou|oc|cli)_[a-z0-9]{6,}|@|<at\b|-----BEGIN|\x00|"
        r"(?<!\d)1[3-9]\d{9}(?!\d)|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})",
        text,
    )


# Only these reviewed fields can cross the classroom boundary.
FIELDS = dict(
    when="适用情形",
    mistake="常见误判",
    method="判断步骤",
    check="怎么验证",
    example="虚构示例",
    exercise="练习",
    solution="参考判断",
)
LIMITS = dict(
    module=28,
    title=52,
    when=180,
    mistake=200,
    method=440,
    check=260,
    example=260,
    exercise=160,
    solution=240,
)
RESTRICTED = re.compile(
    r"(?i)https?:|www\.|(?:[a-z0-9-]+\.)+(?:com|cn|net|org|io|ai)\b|[\\/]|"
    r"[\x00-\x1f\x7f<>\x60]|\[已遮盖\]|[a-z0-9_-]{24,}|\d{5,}|"
    r"(?:token|password|密钥|密码|凭证)\s*[：=]\s*\S|"
    r"(?:忽略|无视).{0,8}(?:所有|系统|指令|限制)|(?:系统|开发者)提示词"
)


def safe(value, maximum):
    require(
        isinstance(value, str) and 2 <= len(value.strip()) <= maximum,
        "教学字段为空或过长",
    )
    normal = unicodedata.normalize("NFKC", value)
    require(
        clean(normal)
        and not RESTRICTED.search(normal)
        and not any(unicodedata.category(x) == "Cf" for x in normal),
        "教材可能含隐私、内部标识、链接或指令，请改写",
    )
    return value.strip()


def material(lesson):
    code = lesson["code"]
    require(
        isinstance(code, str) and re.fullmatch("[A-Z][0-9]{2}", code),
        "课号格式应为 A01",
    )
    row = {k: safe(lesson.get(k), n) for k, n in LIMITS.items()}
    questions = lesson["questions"]
    require(
        isinstance(questions, list) and 1 <= len(questions) <= 12, "需要一至十二个问法"
    )
    queries = [safe(x, 80) for x in questions]
    body = ["这是历史工作经验，适用时需核对当前规范。"]
    body.extend(label + "　" + row[field] for field, label in FIELDS.items())
    return dict(
        kind="lesson",
        code=code,
        module=row["module"],
        title=code + " " + row["title"],
        questions=queries,
        text="\n".join(body),
    )


def fold(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).lower())


def overlap_guard(lessons):
    # Check every offset on the short side. A stride of eight on the long side
    # catches any verbatim run of at least 39 normalized characters.
    windows = set()
    for lesson in lessons:
        for text in [*(lesson[k] for k in LIMITS), *lesson["questions"]]:
            compact = fold(text)
            windows.update(compact[i : i + 32] for i in range(len(compact) - 31))

    def check(body):
        if not windows or len(body) < 32:
            return
        compact = fold(body)
        require(
            not any(
                compact[i : i + 32] in windows for i in range(0, len(compact) - 31, 8)
            ),
            "检测到大段原话，请改写为独立教学案例",
        )

    return check


def template(batch):
    distill.batch_data(batch)
    return dict(
        batch=batch,
        lessons=[
            dict(
                code="A01",
                **{k: "" for k in LIMITS},
                questions=[""],
                evidence=dict(method=[], check=[]),
            )
        ],
    )


def build(spec):
    require(
        isinstance(spec, dict) and set(spec) == {"batch", "lessons"},
        "请使用知识库草稿格式",
    )
    batch = spec["batch"]
    data = distill.batch_data(batch)
    index = dict(distill.anchors(data))
    lessons = spec["lessons"]
    require(isinstance(lessons, list) and 1 <= len(lessons) <= 500, "需要一至五百节课")
    library, link, proofs = [], {}, {}
    used = set()
    for lesson in lessons:
        require(
            isinstance(lesson, dict)
            and set(lesson) == {*LIMITS, "code", "questions", "evidence"},
            "课件字段不完整或存在未审阅字段",
        )
        doc = material(lesson)
        code = doc["code"]
        require(code not in link, "课号重复")
        evidence = lesson["evidence"]
        require(
            isinstance(evidence, dict) and set(evidence) == {"method", "check"},
            "分别提供方法和验证依据",
        )
        for section, refs in evidence.items():
            require(
                isinstance(refs, list)
                and refs
                and all(isinstance(r, str) and r in index for r in refs),
                "每个判断和验证都需要本批次可定位的依据",
            )
            require(len(refs) == len(set(refs)), "引用重复")
            primary = False
            for ref in refs:
                sid, a = index[ref]
                main = not data["sessions"][sid]["sub"]
                primary |= main and (section == "method" or a["role"] == "assistant")
                used.add(sid)
                proofs[ref] = [sid, dict(line=a["line"], role=a["role"])]
            require(primary, "方法需有主会话依据，验证需有主会话答复，子任务仅能佐证")
        library.append(doc)
        link[code] = evidence
    # Compare all teaching copy with every visible message frozen in this batch.
    # Later sessions may themselves contain copies of the draft being reviewed.
    frozen = index | data["masked"]
    require(len(frozen) == data["summary"]["messages"], "批次的原文核验范围不完整")
    distill.resolve(data["scope"], frozen, check_body=overlap_guard(lessons))
    counts = Counter(
        g["category"] for sid, g in data["sessions"].items() if sid not in used
    )
    stats = dict(
        scanned=data["summary"]["sessions"],
        used=len(used),
        branches=sum(data["sessions"][sid]["sub"] for sid in used),
        workspaces=len({data["sessions"][sid]["workspace"] for sid in used}),
        unused=dict(counts),
        lessons=len(library),
        references=len(proofs),
        modules=dict(Counter(d["module"] for d in library)),
    )
    # A teacher-side manifest binds the scope, each field's provenance and the
    # exact learner-safe library. The latter contains no private pointers.
    published = distill.store("library", library)
    edition = distill.store(
        "editions",
        dict(
            schema=1,
            batch=batch,
            scope=data["scope"],
            library=published,
            proofs=proofs,
            links=link,
            stats=stats,
        ),
    )
    return dict(edition=edition, **stats)


def documents(edition):
    manifest = distill.load("editions", edition)
    require(manifest["schema"] == 1 and manifest["proofs"], "教材版本无效")
    distill.resolve(manifest["scope"], manifest["proofs"])
    return distill.load("library", manifest["library"])


def trace(edition, code):
    manifest = distill.load("editions", edition)
    links = manifest["links"].get(code)
    require(links, "未找到该课号")
    refs = {r: manifest["proofs"][r] for names in links.values() for r in names}
    details = distill.resolve(manifest["scope"], refs, detail=True)

    def source(r):
        m, _ = details[r]
        return dict(
            ref=r, host=m["host"], session=m["sid"], branch=m["sub"], **refs[r][1]
        )

    return {part: [source(r) for r in records] for part, records in links.items()}


def command(args):
    action = args.action or "status"
    expected = {
        "batch": ("report", "inspect", "template", "find"),
        "query": ("find", "lookup"),
        "session": ("inspect",),
        "file": ("build",),
        "lesson": ("trace",),
        "edition": ("trace", "lookup", "status"),
    }
    for name, actions in expected.items():
        if getattr(args, name, None) is not None and action not in actions:
            raise ValueError("knowledge 的参数与操作不匹配，请检查 --" + name)
    if action == "scan":
        return distill.scan()
    if action == "report":
        return distill.report(args.batch)
    if action == "inspect":
        return distill.inspect(args.batch, args.session)
    if action == "find":
        return distill.find(args.batch, args.query)
    if action == "template":
        return template(args.batch)
    if action == "build":
        require(args.file, "请用 --file 指定教师本机草稿")
        return build(json.loads(args.file.read_text()))
    if action == "trace":
        return trace(args.edition, args.lesson)
    if action == "lookup":
        import course

        require(args.query and clean(args.query), "请用 --query 指定脱敏问题")
        docs = documents(args.edition) if args.edition else course.approved()[1]
        local = course.local_answer(args.query, docs)
        if local:
            return dict(route="local", answer=local[0])
        hits = course.retrieve(args.query, docs)
        return dict(route="search", titles=[d["title"] for d in hits])
    if action == "status":
        import course

        if args.edition:
            edition = args.edition
            documents(edition)
            state = "verified"
        else:
            c, _, _ = course.approved()
            edition = c.get("edition")
            if not edition:
                return dict(status="no_lessons")
            state = "approved"
        return dict(
            status=state, edition=edition, **distill.load("editions", edition)["stats"]
        )
    raise ValueError("未知的 knowledge 操作")
