"""Interactive onboarding. No default-profile switching, no secrets in config."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from permissions import EVENT, PLAN, apply_url, inspect_version, missing, validate

HOME = Path(os.environ.get("MENTOR_HOME", Path.home() / ".agent-mentor"))
CONFIG = HOME / "feishu.json"
PROFILE = "agent-mentor"
HERE = Path(__file__).resolve().parent


def launch(url):
    print(url, flush=True)
    if sys.platform == "darwin":
        ok = subprocess.run(["/usr/bin/open", url]).returncode == 0
    else:
        ok = webbrowser.open(url)
    if not ok:
        print("无法自动打开浏览器，请使用上方链接。")


def cli():
    tool = os.environ.get("MENTOR_LARK_CLI") or shutil.which("lark-cli")
    if not tool:
        for path in [
            HERE / ".tools/node_modules/@larksuite/cli/bin/lark-cli",
            *sorted(
                (Path.home() / ".npm/_npx").glob(
                    "*/node_modules/@larksuite/cli/bin/lark-cli"
                )
            ),
        ]:
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
        raise ValueError(
            "未找到 lark-cli。请使用安装命令或运行 npm install -g @larksuite/cli"
        )
    return tool


def call(*args, profile=True, secret=None, read=True, timeout=45):
    cmd = [cli()] + (["--profile", PROFILE] if profile else []) + list(args)
    p = subprocess.run(
        cmd, input=secret, text=True, capture_output=True, timeout=timeout
    )
    if p.returncode:
        raise ValueError(
            "飞书 CLI 操作失败，请检查网络、钥匙串、应用发布状态和对应权限。步骤 "
            + " ".join(args[:2])
        )
    if read:
        return json.loads(p.stdout)


def profile_id():
    profiles = call("profile", "list", profile=False) or []
    return next((x["appId"] for x in profiles if x["name"] == PROFILE), None)


def register():
    """The CLI renders its native QR on stderr and stores credentials itself."""
    if existing := profile_id():
        return validate(existing)
    print(
        "请用飞书扫描下方二维码并确认创建独立应用，如可命名请填写 Agent Mentor。",
        flush=True,
    )
    # Never capture the CLI registration response in the project or logs.
    cmd = [
        cli(),
        "config",
        "init",
        "--new",
        "--name",
        PROFILE,
        "--brand",
        "feishu",
        "--lang",
        "zh_cn",
    ]
    result = subprocess.run(cmd, stdout=subprocess.DEVNULL, timeout=660)
    app = profile_id()
    if result.returncode or not app:
        raise ValueError(
            "扫码未完成或二维码已过期。请重新运行配置飞书，已保存的专用应用会自动复用。"
        )
    return validate(app)


def select_app(requested=None):
    existing = profile_id()
    saved = json.loads(CONFIG.read_text())["app_id"] if CONFIG.exists() else None
    if requested and saved and requested != saved:
        raise ValueError("与已保存的 Mentor 应用不一致，未覆盖。")
    expected = requested or saved
    if expected and expected != existing:
        raise ValueError(
            "本地绑定与飞书专用配置不一致，请检查 agent-mentor 配置，未重复创建。"
        )
    return validate(existing) if existing else register()


def check_console(app):
    if profile_id() != app:
        raise ValueError("专用配置与应用 ID 不匹配")
    raw = call(
        "api",
        "GET",
        f"/open-apis/application/v6/applications/{app}/app_versions",
        "--params",
        '{"lang":"zh_cn","page_size":2}',
        "--as",
        "bot",
    )
    enabled, event = inspect_version(raw)
    info = call("auth", "scopes", "--json")
    if info.get("appId") != app:
        raise ValueError("应用标识不一致")
    if "userScopes" in info:
        enabled["user"] = set(info["userScopes"])
    gaps = missing(enabled)
    for k, v in gaps.items():
        print(k, "缺少或未能核实", len(v), " ".join(v))
    if any(gaps.values()):
        print("补开权限", apply_url(app, gaps))
    if not event:
        print("需添加事件并发布", EVENT)
    return not any(gaps.values()) and event


def oauth():
    data = call(
        "auth", "login", "--scope", " ".join(PLAN["user"]), "--no-wait", "--json"
    )
    url = data.get("verification_url") or data.get("verification_uri_complete")
    if (
        not url
        or urlparse(url).scheme != "https"
        or not (urlparse(url).hostname or "").endswith(".feishu.cn")
    ):
        raise ValueError("OAuth 链接异常，未打开")
    launch(url)
    print("在浏览器完成教师授权，授权确认前不会启动监听。", flush=True)
    call("auth", "login", "--device-code", data["device_code"], read=False, timeout=660)


def doctor(app):
    ok = check_console(app)
    status = call("auth", "status", "--verify", "--json")
    if status.get("appId") != app:
        raise ValueError("登录应用不匹配")
    user = status.get("identities", {}).get("user", {})
    gaps = set(PLAN["user"]) - set(user.get("scope", "").replace(",", " ").split())
    print("教师 OAuth 缺项", sorted(gaps))
    if not user.get("verified") or not user.get("refreshExpiresAt") or gaps:
        print("检查教师登录与安全设置中的刷新 user_access_token，发布后重新授权。")
        ok = False
    decision = call("event", "consume", EVENT, "--as", "bot", "--dry-run")["data"][
        "decision"
    ]
    print("事件预检", decision.get("status"))
    return ok and decision.get("status") == "ready"


def setup(app=None):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (HOME / "setup.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有安装向导正在运行，请在原窗口继续。")
        return configure(select_app(app))


def configure(app):
    temp = CONFIG.with_suffix(".tmp")
    temp.write_text(json.dumps({"app_id": app, "profile": PROFILE}))
    temp.replace(CONFIG)
    print("已读取 Mentor 专用应用，接下来自动打开批量申请页。")
    print(
        "应用身份",
        len(PLAN["tenant"]),
        "项，用户身份",
        len(PLAN["user"]),
        "项。两种身份分别核对。",
    )
    launch(apply_url(app))
    print(
        "若页面未带齐两种身份，请在权限管理 → 批量导入中粘贴以下文件内容：",
        HERE / "feishu-scopes.json",
    )
    print(
        "开启机器人、长连接、订阅",
        EVENT,
        "，安全设置开启刷新 user_access_token。配置可用范围，创建版本、审批并发布。",
    )
    print("若长连接要求先连通，请在测试应用中按 README 第 4 步完成验证。")
    input("发布后回车检查。等待审批时可退出，重新运行继续。")
    if not check_console(app):
        return False
    oauth()
    ready = doctor(app)
    print(
        "权限与事件预检通过，尚未启用群收发。"
        if ready
        else "尚有待验证项，请按提示处理后运行 doctor。"
    )
    return ready
