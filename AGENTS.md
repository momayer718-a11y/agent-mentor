# Agent Mentor

项目根用于插件开发和教师侧管理。业务调度、教师原会话和教学答疑按独立权限处理。未经教师指定不索引正文。不要在仓库、聊天或日志收集密钥、授权响应和学员数据。禁止把教师检索结果直接发送到群。任何新增飞书能力都要核对应用与用户权限，更新 permissions.py 与 feishu-scopes.json，保持安装入口和回读检查一致。
验证用 python3.14 -B -m unittest discover -s tests。安装测试使用临时 CODEX_HOME 和模拟消息。
