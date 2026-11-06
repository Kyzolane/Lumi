# Lumi 部署快照

当前组合：AstrBot 4.29.4 + SnowLuma 2.4.0；NapCat 已移除。保存日期：2026-11-06。

这是代码与部署配置备份，包含 8 个插件的当前源码、WebUI 资源、人设、脱敏配置，以及生图、B站解析、Breeze 语音等定制修复。完整文件位于 `lumi-snapshot.tar.gz`。

不包含聊天记录、长期记忆、知识库、历史附件、语音样本、QQ/微信/B站登录态、OAuth 凭据、API key 或服务器 SSH 私钥。恢复后必须重新授权和填写密钥。

## 恢复到新 Linux 服务器

准备 Docker Engine、Docker Compose v2、Python 3，在本仓库目录执行：

```sh
python3 prepare.py
docker compose build astrbot
docker compose up -d
```

首次启动产生数据库后，恢复人设：

```sh
docker compose stop astrbot
sudo python3 restore_personas.py
docker compose start astrbot
```

自己电脑建立管理连接（替换 YOUR_SERVER）：

```sh
ssh -N -L 16185:127.0.0.1:6185 -L 15099:127.0.0.1:5099 -L 16081:127.0.0.1:6081 ubuntu@YOUR_SERVER
```

访问 AstrBot `http://127.0.0.1:16185/`、SnowLuma 配置 `http://127.0.0.1:15099/`、QQ 桌面 `http://127.0.0.1:16081/`。prepare.py 为 AstrBot 生成随机初始密码，保存在仅本机可读的 `runtime/local-credentials.txt`，首次登录按提示更换。SnowLuma 按镜像首次启动提示获取管理访问方式，并设置新的管理密码/令牌。不要公开可能含临时凭据的启动日志。

### 重新配置

1. 填写 AstrBot 服务商 API key，注意 `provider_sources[].key` 也已清空；重新配置微信。
2. Codex OAuth 插件重新授权。普通聊天保持 `gpt-6.1-sol`、Medium；生图已修复复杂度继承错误。
3. Breeze 插件填入 API key 与 voice_id；B站插件重新登录。
4. SnowLuma 登录 QQ，确认启用 `onebot.example.json` 内的连接。prepare.py 已为快照里的账号复制对应文件；换账号时请用新账号的配置文件名或通过 UI 导入。WebSocket 客户端连接 `ws://astrbot:6199/ws`。
5. 检查管理员、群白名单、人设绑定及平台 ID。`qq-napcat` 是 AstrBot 内部历史平台名，保留它用于兼容已有白名单，不代表部署 NapCat。

先在私聊验证普通回复、看图、生图、B站和 `/语音`，再开放群聊。

## 文件与边界

- `compose.yml` 固定当前镜像摘要，管理端口仅监听服务器本机。
- `requirements-runtime.txt` 保存实际依赖版本；镜像原有的 AstrBot、pip、uv 不重复安装。
- `snapshot-manifest.json` 记录容器版本及插件上游提交；定制源码以快照为准。
- `redaction-report.json` 记录脱敏字段和排除项；`file-checksums.json` 校验快照内容。
- 保留插件各自 LICENSE/NOTICE，不替第三方源码更换许可证。

这是一次快照，不会自动备份未来修改。已完成文件校验及离线恢复脚本检查；尚未在全新服务器完成外部账号重新登录后的端到端验证。镜像仍需从上游拉取，固定摘要不是镜像离线备份。私有运行状态如需保存，请另做加密备份并自行保管。
