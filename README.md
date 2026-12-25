# Agent Mentor · 0.2.0

macOS 教师侧试运行版。独立 Codex 插件、飞书应用配置、教师私库索引、离线教学预览。暂不常驻、不向真实群发送消息、不调用付费模型。

## 从 GitHub 安装

准备好下方依赖后，在 macOS 终端运行以下命令。请保留克隆目录，Codex 的本地插件市场会引用它。

```sh
git clone https://github.com/momayer718-a11y/agent-mentor.git
cd agent-mentor
./安装.command
```

只想看演示时，克隆后运行 `python3.14 -B plugin/mentor.py preview`，无需登录飞书。

## 安装与首次运行

1. 准备 Python 3.14、Codex CLI 和飞书官方 lark-cli。缺少 lark-cli 时安装脚本会用 npm 安装 1.0.101 到插件的 .tools 目录。双击「安装.command」，在 Codex 中安装本地插件，随即打开飞书配置。手动在插件市场安装只会安装 Skill，请从插件目录启动「配置飞书.command」完成首次配置。
2. 首次运行由飞书 CLI 显示二维码，用飞书扫码确认创建应用。无需手填 App ID 或 App Secret。凭据由 CLI 保存，安装器只回读 agent-mentor 专用配置的 App ID，随后自动打开批量权限页。重新运行复用原应用，扫码超时后重新运行即可。若组织禁止创建应用，需联系管理员。不要将二维码或验证链接发给他人。
3. 在飞书核对应用与用户两种身份，尤其两边都需要的文档读取权限。若页面没有完整预选，请在「权限管理 → 批量导入」使用 plugin/feishu-scopes.json 的全部内容。可在项目根运行 pbcopy < plugin/feishu-scopes.json。完整申请覆盖已规划的资料读取和教学副本发布。用户侧不申请代用户发信、改源文档或改共享权限。管理员审批和单份文档授权仍需分别满足。
4. 确认机器人能力已启用，核对应用名称与头像。安全设置中打开「刷新 user_access_token」。事件与回调中选择长连接，订阅 im.message.receive_v1。若控制台要求先建立连接，在专用 profile 创建后另开终端运行 lark-cli --profile agent-mentor event consume im.message.receive_v1 --as bot --timeout 2m，连接验证后停止。此时不要将应用加入真实群。设置可用范围、创建版本并发布。
5. 终端回车后检查已发布版本，再弹出教师 OAuth。CLI 自动附加 offline_access。审批未完成可重新运行「配置飞书.command」。自检通过后仍需单独核验授权文件、目标群、长连接及真实回复。安装流程不会加入群、改文档权限或试发消息。

## 本机命令

从项目根运行 python3.14 -B plugin/mentor.py，后接以下子命令。

| 命令 | 效果 |
|---|---|
| permissions --app-id cli_实际标识 | 仅弹出批量开通链接，不提交 |
| doctor | 核对专用 profile、已发布版本、两类权限、事件、教师登录及续期字段 |
| inventory | 列出本机 Codex 和 Claude Code 日志的目录、会话及文件数，仅读取识别元数据所需的记录 |
| sync | 从授权目录建立或更新教师本地 SQLite 索引。按文件变化重建，清理移除和排除项 |
| search --query '关键词' | 返回匹配的教师私有片段与原始行号 |
| preview | 使用 demo.json 模拟一次获准课程的群答疑，不访问教师库或飞书 |

先在 ~/.agent-mentor 创建权限为 700 的目录，将 plugin/scope.example.json 复制到其中并改名为 scope.json。include 和 exclude 使用绝对目录，allow_only 只允许包含项，all_except 会覆盖两种客户端内除排除项外的所有目录。子任务默认关闭，可显式开启 subagents。更改后重新 sync。MENTOR_HOME 可指定独立数据目录，CODEX_HOME 和 CLAUDE_CONFIG_DIR 指定各自的来源根。禁止将索引放到同步盘或项目内。

## 当前边界

目录按真实路径筛选，还未绑定桌面项目 ID。子任务和分叉未建立跨会话继承关系。当前按文件增量，初版只索引可见的用户和助手文本，工具结果、跨客户端证据、自动监听、飞书教材审核发布、隔离模型和群聊收发待实现。SQLite 依赖本机文件权限与磁盘保护，基础遮盖无法识别所有敏感信息。旧内容需重新 sync 才会从索引逻辑删除。请先用测试目录，勿把私库当作群答疑来源。

## 权限依据

- [飞书 CLI 批量申请链接](https://github.com/larksuite/cli/blob/main/internal/errclass/classify.go) 的 ConsoleURL
- [已发布版本与事件核验](https://github.com/larksuite/cli/blob/main/internal/appmeta/app_version.go)
- [官方 CLI 权限目录](https://open.feishu.cn/lark-cli/apis/scopes.json)，另含实际应用版本核实的群 @ 和应用自身管理权限
- [用户续期要求](https://github.com/larksuite/cli/blob/main/internal/auth/no_refresh_token.go)

扫码创建依赖 [飞书 CLI 注册流程](https://github.com/larksuite/cli/blob/v1.0.101/cmd/config/init_interactive.go)。应用创建、企业审批、事件配置和个人 OAuth 分开校验。安装器不会自动代用户同意。
