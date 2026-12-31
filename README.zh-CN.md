# Agent Mentor · 0.5.0

[English](README.md) · **简体中文** · [日本語](README.ja.md) · [한국어](README.ko.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

macOS 教学插件。索引教师指定范围内的 Codex、Claude Code 工作会话，把经验整理为有依据、能练习的课程。学员在飞书群里 @ 机器人，可以看课程目录、自测，或者用自己的话提问。独立 Codex 项目只收到与问题匹配的获准教材，飞书机器人引用原消息回复。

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

## 先划定教师私库范围

下面的命令从仓库根目录运行。安装插件不会自动读取所有会话。先盘点项目和目录，再选择全量排除模式或仅包含模式。盘点仅读取识别会话所需的元数据。

```sh
python3.14 -B plugin/mentor.py projects
python3.14 -B plugin/mentor.py inventory
python3.14 -B plugin/mentor.py scope --mode all_except --subagents
python3.14 -B plugin/mentor.py scope --mode all_except --subagents --apply
python3.14 -B plugin/mentor.py coverage
```

`scope` 默认预览。加 `--apply` 才保存到 `~/.agent-mentor/scope.json` 并立即同步。全量模式包含以后新增的项目与工作区。可以在首次启用时就加以下排除选项，也能随时追加或撤销，已有的其他规则会保留。

```sh
# 一次排除多个项目或目录时，重复传相应参数。示例名称和目录需替换。
python3.14 -B plugin/mentor.py scope --exclude-project '个人笔记' --exclude "$HOME/私人资料" --apply
python3.14 -B plugin/mentor.py scope --restore-project '个人笔记' --restore "$HOME/私人资料" --apply
# 只收指定工作区，忽略子任务。用 --uninclude 移除某个包含项。
python3.14 -B plugin/mentor.py scope --mode allow_only --include "$HOME/工作" --no-subagents --apply
```

- 项目使用桌面 Codex 的项目 ID 或唯一名称，重名请传完整 ID。记录项目 ID 和当时的根目录，后续也检查当前绑定的根目录。没有项目归属的会话按工作目录识别。Claude Code 按工作目录识别。目录包含下级目录，排除优先。若多个项目共用被排除的根目录，该目录下的会话都会排除。
- 默认屏蔽 Mentor 数据目录、插件目录、Agent Mentor 和 Mentor Classroom 项目及同名工作区、疑似含密钥的目录。已识别的分叉及子任务继承父级排除，找不到父级的子任务、跨入排除目录的会话暂停接入。子任务可用 `--subagents` 重新开启。
- 扫描 Codex 的 sessions、archived_sessions 和 Claude Code 的 projects，支持 JSONL 和 Zstandard 压缩文件。索引可见问答、工具名及可识别的执行状态。跳过系统消息、推理、工具参数和原始输出。相同来源与会话 ID 只计一次，查询会合并重复命中。
- 未改动文件跳过正文。追加写入校验旧前缀后只解析新记录。截断、替换、改写或变化的压缩文件按文件重建。删除或被排除的资料会从检索中清除。范围改变而同步尚未完成时，旧索引不会返回搜索结果。工作中的半行、异常格式或超长记录会隔离该文件，后续同步自动复查。
- `coverage` 显示上次扫描。用 `sessions`、`covered`、`excluded_sessions`、`failed_sessions` 区分会话总数、覆盖、排除和失败。另看 `failed`（含无法识别元数据的文件）、`registry_unmatched`（登记库有记录但未发现同 ID 文件）、`scope_current`（本地规则是否已同步）。文件数可高于会话数。索引记录数包含工具执行信息。

## 把工作经验整理成课程

先完成一次私库同步。下方命令在教师电脑上运行。关于证据的输出仅供教师核对，不要粘贴到群里。示例使用虚构的图书借阅项目。公开仓库没有任何真实课程、会话、群配置或预先批准的版本。

### 1. 确定这一批会话

```sh
python3.14 -B plugin/mentor.py knowledge scan
python3.14 -B plugin/mentor.py knowledge report --batch BATCH
python3.14 -B plugin/mentor.py knowledge find --batch BATCH --query '借阅 核实'
python3.14 -B plugin/mentor.py knowledge inspect --batch BATCH --session SESSION
```

用扫描结果的 `batch` 替换 BATCH，用报告里的短会话标识替换 SESSION。扫描依据最近一次成功同步的索引，按宿主和原生会话标识去重。记录会话、文件、工作区、重复消息和候选依据的数量。问题、纠正、条件、异常、做法、验证与结果由本机规则初筛。空记录、纯问题和重复运行分组统计。标签只能帮助定位证据。

`find` 在固定批次中找关键词，合并重复表述，最多展示十二条教师线索。`inspect` 按提问划分处理过程，优先展示有纠错和验证的部分。每条线索带 `ref`、角色和原始行号。请回到原轮次核实结论，区分当时建议、实际操作、失败原因、后续纠正与今天的规范。工具回执、子任务以及重复出现的说法都不能单独证明结论。

### 2. 编写、编译与核对

可请安装在教师端的 Mentor Skill 根据已授权的线索整理草稿。脚本会生成候选与空白模板，课程内容由教师或其授权的助手改编。不要在仓库中保存草稿。

```sh
umask 077
python3.14 -B plugin/mentor.py knowledge template --batch BATCH > "$HOME/.agent-mentor/draft.private.json"
```

将草稿的 `lessons` 数组填入课程。每节课有唯一课号、章节、标题、常见问法、适用条件、误判、方法、验证、虚构例子、练习和答案。以下是一个数组元素，两个占位引用请替换为本批次的真实 `ref`。

```json
{
  "code": "A01",
  "module": "图书管理",
  "title": "查到馆藏后怎样确认能否借阅",
  "questions": ["有馆藏就能借吗", "同名书如何定位"],
  "when": "同一书名有几份副本时。",
  "mistake": "看到目录中有书就答应读者一定能借到。",
  "method": "先匹配版次，再定位具体副本和架位。",
  "check": "逐本检查借阅状态与实际位置。",
  "example": "两本同名书中，一本已出借，另一本只供室内阅读。",
  "exercise": "这两本中哪一本现在能带回家？",
  "solution": "目前都不能。需要再查可外借的在架副本。",
  "evidence": {"method": ["METHOD_REF"], "check": ["CHECK_REF"]}
}
```

```sh
python3.14 -B plugin/mentor.py knowledge build --file "$HOME/.agent-mentor/draft.private.json"
python3.14 -B plugin/mentor.py knowledge status --edition EDITION
python3.14 -B plugin/mentor.py knowledge trace --edition EDITION --lesson A01
python3.14 -B plugin/mentor.py knowledge lookup --edition EDITION --query '有馆藏就能借吗'
```

用编译返回的 `edition` 替换 EDITION。编译核对整批可见消息、来源范围、私密模式及长段原话重合。方法需要主会话依据，验证需要主会话中的答复。子任务只能补充。编译器不判定一项主张是否正确，也不能代替对个人信息、传播权限和适用范围的审阅。

教师可通过 `trace` 找回依据的宿主、会话和行号。`lookup` 只做本地检索，指定版本时仅检索该教材，省略版本时查当前批准的整门课程。教材与证据清单分别存放在私有目录下，编译本身不会改变群答疑。

### 3. 绑定原有群或新建课堂

首次绑定先按下方说明运行 `classroom`。已有群无需再次创建。新教材可以和原有的授课片段共存。

```sh
python3.14 -B plugin/mentor.py review --edition EDITION
python3.14 -B plugin/mentor.py approve --edition EDITION --digest REVIEW_DIGEST
python3.14 -B plugin/mentor.py knowledge status
python3.14 -B plugin/mentor.py rehearse --query '有馆藏就能借吗'
# 仅有持续回复授权时，重新绑定常驻服务
python3.14 -B plugin/mentor.py service install --listen reply --interval 60
```

核实审阅输出中的群、全体成员、原片段、课文、问法、练习、答案与期限后，再使用审阅输出的 REVIEW_DIGEST 批准。它与 EDITION 不同。新版本替换上一版经验课，保留原有独立片段和期限。若要卸下经验课并保留已有片段，两步均使用 `--edition none` 并重新绑定。停用整个课程用 `revoke`。

学员每次在群里真实 @ 机器人，发送「课程目录」「第1章」「A01」「A01 练习」「A01 答案」或直接提问。目录、单课和自测题与参考答案直接取自已批准课文，不调用模型。要点评自己的思路，可以提问「A01 我的答案是两本都可借，我只看了目录。这样对吗？」。课号让机器人定位同一道题，无需保存学员的多轮对话。请勿提交个人信息。

自然问题依据中英文词项、常见问法和标题排序，最多给模型六段。未匹配时提示补充问题。群内引用只显示授课标题与课号。

后续工作进入私库后不会自动公开。普通追加不改变旧依据。引用被改写、删除、移出范围或课程版本变化时会阻止按原批准继续发送。重新核实并编译、审阅、批准后再安装服务。撤销会停止使用，保留教师侧本地材料，不会撤回已经发出的群消息。

## 登录后常驻

只需后台同步私库时，可以直接运行 `python3.14 -B plugin/mentor.py service install --listen off --interval 60`。需要群答疑时，先完成下方课程审阅、批准和演练，并停止前台监听。三种模式共用一个当前用户服务，安装会替换原模式。

```sh
# 仅在有持续群回复授权时运行
python3.14 -B plugin/mentor.py service install --listen reply --interval 60
python3.14 -B plugin/mentor.py service status
python3.14 -B plugin/mentor.py service restart
# 停止并移除登录启动项，保留本机私库和课程
python3.14 -B plugin/mentor.py service stop
```

- `off` 只同步。置为 `receive` 时只记录命中已批准群、发言者和真实 @ 的事件状态，不推理、不回复。置为 `reply` 才会使用已批准课程回复。需要持续使用同一批材料时，先运行 `review --until-revoked`，核对群、成员和全部内容，再运行 `approve --until-revoked --digest REVIEW_DIGEST`。不带此选项时保留已有期限。
- macOS 当前用户登录时由 launchd 启动，服务名为 `local.agent-mentor.classroom`。运行代码独立保存在本机数据目录的 runtime 下。每次同步完成后默认等待 60 秒，支持 10 至 86400 秒。索引和监听互相独立。进程异常退出会重启，网络异常时按退避间隔重连。关机、退出登录、休眠和断网会影响在线接收，不补发离线期间的消息。
- 查看 `service status` 的 `running`、`live.listener` 和 `live.indexer`。正常连接为 `subscribed`，索引为 `syncing` 或 `waiting`。进程存在但心跳过期不会显示 `live`。若出现 `partial`，查 `coverage` 的文件错误与未匹配数。已批准的群、成员、材料或期限变化会阻止按原授权发送。`awaiting_approval` 表示暂停监听，请核实并重新审阅、批准和绑定。使用 `revoke` 撤销后，私库仍可继续同步。
- 更换课程、升级插件、移动 CLI 路径后重新执行 `service install`，用新代码和批准版本重新绑定。`restart` 沿用已安装的版本与模式。macOS 需允许后台进程访问所选来源。课程材料放在不可访问的位置时请检查本机隐私设置。

## 飞书群内问答

教学服务默认关闭。只使用 Mentor 的应用身份接收与回复。学员在飞书客户端手动 @ 即可，不需要给插件代用户发信权限。机器人需已加入内部测试群，开通应用身份的群信息、成员读取、群内 @、机器人发送等权限，并完成长连接事件订阅。完整的教师 OAuth 诊断和机器人收发分开，本地材料的群答疑不依赖用户令牌。

### 第一步　准备教学项目和材料

使用支持实验性项目管理和 isolatedDynamicTools 的桌面 Codex App Server，先登录 ChatGPT。macOS 默认查找 ChatGPT.app 自带的 codex，也可用 MENTOR_CODEX 指定受信任的绝对路径。下列示例中的群 ID 和模型要换成自己的真实值。

```sh
python3.14 -B plugin/mentor.py classroom --chat oc_example --model YOUR_MODEL --days 7
python3.14 -B plugin/mentor.py add --kind document --file README.zh-CN.md --range 22-23 --title 安装说明
python3.14 -B plugin/mentor.py search --query 扫码
python3.14 -B plugin/mentor.py add --kind codex --session SESSION_ID --line 123 --range 1-2 --title 安装经验
python3.14 -B plugin/mentor.py review
```

- classroom 自动注册独立的 Mentor Classroom 项目并记录成员清单。首版一个 MENTOR_HOME 绑定一个群，要求所有成员均获授权，群里只有一名机器人。成员变化需要重新核验和审阅。
- search 依赖上方的教师私库同步。已知消息编号时也可直接选取主会话。--line 是 JSONL 的消息行号，--range 是该消息内的可见文本行号，两者均从 1 开始，结束行也包含在内。Claude Code 用 --kind claude。文档支持 Markdown 和 TXT。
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

推荐用 scope 管理规则。若手动编辑，可参考 plugin/scope.example.json。修改后运行 sync。MENTOR_HOME 可指定独立数据目录，CODEX_HOME 和 CLAUDE_CONFIG_DIR 指定各自的来源根。禁止将索引放到同步盘或项目内。

## 当前边界

教师私库保存在本机 SQLite 明文数据库，依赖文件权限和磁盘保护。基础遮盖无法识别所有敏感内容，移除记录不代表取证级擦除。项目归属依赖当前本地登记表和日志元数据，无法推断从未记录的项目关联。升级自旧版本时首次同步会从原文件重建缓存。群问答只检索逐段审阅的教材，不向学员开放教师私库，也不自动把新会话、飞书文档或工具输出发布到群。

在仓库根运行 `python3.14 -B -m unittest discover -s tests` 即可离线验证索引、范围变更、群消息过滤、监听和回执。

## 权限依据

- [飞书 CLI 批量申请链接](https://github.com/larksuite/cli/blob/main/internal/errclass/classify.go) 的 ConsoleURL
- [已发布版本与事件核验](https://github.com/larksuite/cli/blob/main/internal/appmeta/app_version.go)
- [官方 CLI 权限目录](https://open.feishu.cn/lark-cli/apis/scopes.json)，另含实际应用版本核实的群 @ 和应用自身管理权限
- [用户续期要求](https://github.com/larksuite/cli/blob/main/internal/auth/no_refresh_token.go)

扫码创建依赖 [飞书 CLI 注册流程](https://github.com/larksuite/cli/blob/v1.0.101/cmd/config/init_interactive.go)。应用创建、企业审批、事件配置和个人 OAuth 分开校验。安装器不会自动代用户同意。
