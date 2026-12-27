# Agent Mentor · 0.3.0

macOS 教学插件。把获准的 Codex、Claude Code 历史消息和文档片段组成课程，在独立 Codex 项目中回答飞书群内的 @ 提问，并引用原消息回复。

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

## 飞书群内问答

教学服务默认关闭。只使用 Mentor 的应用身份接收与回复。学员在飞书客户端手动 @ 即可，不需要给插件代用户发信权限。机器人需已加入内部测试群，开通应用身份的群信息、成员读取、群内 @、机器人发送等权限，并完成长连接事件订阅。完整的教师 OAuth 诊断和机器人收发分开，本地材料的群答疑不依赖用户令牌。

### 第一步　准备教学项目和材料

使用支持实验性项目管理和 isolatedDynamicTools 的桌面 Codex App Server，先登录 ChatGPT。macOS 默认查找 ChatGPT.app 自带的 codex，也可用 MENTOR_CODEX 指定受信任的绝对路径。下列示例中的群 ID 和模型要换成自己的真实值。

```sh
python3.14 -B plugin/mentor.py classroom --chat oc_example --model YOUR_MODEL --days 7
python3.14 -B plugin/mentor.py add --kind document --file README.md --range 20-21 --title 安装说明
python3.14 -B plugin/mentor.py search --query 扫码
python3.14 -B plugin/mentor.py add --kind codex --session SESSION_ID --line 123 --range 1-2 --title 安装经验
python3.14 -B plugin/mentor.py review
```

- classroom 自动注册独立的 Mentor Classroom 项目并记录成员清单。首版一个 MENTOR_HOME 绑定一个群，要求所有成员均获授权，群里只有一名机器人。成员变化需要重新核验和审阅。
- search 依赖下方的教师私库同步。已知消息编号时也可直接选取主会话。--line 是 JSONL 的消息行号，--range 是该消息内的可见文本行号，两者均从 1 开始，结束行也包含在内。Claude Code 用 --kind claude。文档支持 Markdown 和 TXT。
- 可选用 add --kind feishu --doc DOC_TOKEN --range 2-4 --title 教材，引入专用机器人有权查看且可改编和分发的飞书文档。范围基于 CLI 返回的 Markdown 行号。原件受限时应先制作获准的教学版本。请勿把私密信息写入标题。
- review 输出实际片段及版本摘要。核对允许交给模型和目标群的材料、受众及期限。申请权限不等同于获得传播许可。课程配置在 ~/.agent-mentor/course.json，需更换来源时先 revoke，再修改配置并重新审阅。

### 第二步　先演练，再接收一条提问

```sh
python3.14 -B plugin/mentor.py approve --digest REVIEW_DIGEST
python3.14 -B plugin/mentor.py rehearse --query '扫码过期怎么办？'
python3.14 -B plugin/mentor.py listen --once
```

approve 只接受刚核对的版本。rehearse 使用模拟事件和虚拟消息 ID，核验真实群成员，调用真实模型，校验 CLI 回复请求，不发消息。ask --query 可只测试检索与推理。推理使用当前 Codex 账户额度。

等到监听报告连接成功，在目标群中用飞书的 @ 菜单选择该机器人并提问。系统核对真实提及、群和发送者，按中英文关键词选至多六段材料，逐问创建禁止工具和继承指令的临时线程，核对来源编号、敏感模式与当前授权，再以机器人身份引用原消息。无匹配仅提示补充问题。临时线程不会在侧栏保留完整历史。

### 第三步　核验与停用

- audit 查看最近 50 个本地回执，包括原消息、回复 ID、线程、轮次、模型与来源类别。相同原消息只登记一次。确认网络或授权恢复后，可用 resume --message om_example 处理 queued 或 prepared。running 和 sending 可能已执行，禁止自动重试，先在群中核对。
- listen 不带 --once 将持续前台答复，需有持续授权。Ctrl+C 停止。revoke 撤销当前课程，已发内容不会自动撤回。重新授权后需重启监听。
- 一个进程串行处理，不补拉离线历史，不提供跨轮记忆。群成员或来源片段变化会阻止旧版继续发送。核验与实际发送之间存在短暂时间差。请使用受控群并关闭新成员查看旧消息。敏感词和引用编号校验无法保证语义完全正确。
- 本地 SQLite 明文存放待处理问题和待发答案，完成后清空正文，异常任务在超过一天后下次打开台账时清理正文。状态和回执保留用于对账。请保护本机目录。不要将索引、群配置、令牌或真实消息提交到 Git。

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

目录按真实路径筛选，还未绑定桌面项目 ID。子任务和分叉未建立跨会话继承关系。当前按文件增量，初版只索引可见的用户和助手文本，工具结果、跨客户端证据合并、自动生成教材和后台常驻暂未实现。SQLite 依赖本机文件权限与磁盘保护，基础遮盖无法识别所有敏感信息。旧内容需重新 sync 才会从索引逻辑删除。请先用测试目录，勿把私库当作群答疑来源。

## 权限依据

- [飞书 CLI 批量申请链接](https://github.com/larksuite/cli/blob/main/internal/errclass/classify.go) 的 ConsoleURL
- [已发布版本与事件核验](https://github.com/larksuite/cli/blob/main/internal/appmeta/app_version.go)
- [官方 CLI 权限目录](https://open.feishu.cn/lark-cli/apis/scopes.json)，另含实际应用版本核实的群 @ 和应用自身管理权限
- [用户续期要求](https://github.com/larksuite/cli/blob/main/internal/auth/no_refresh_token.go)

扫码创建依赖 [飞书 CLI 注册流程](https://github.com/larksuite/cli/blob/v1.0.101/cmd/config/init_interactive.go)。应用创建、企业审批、事件配置和个人 OAuth 分开校验。安装器不会自动代用户同意。
