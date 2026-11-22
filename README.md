# Lumi 养成计划

Lumi（QQ / 微信聊天机器人）的源码、定制插件、人设、脱敏配置与可复现部署仓库。

当前线上组合：**AstrBot 4.29.4** + **SnowLuma 2.4.0**（OneBot v11 反向 WS，NapCat 已移除）。

## 仓库结构

```text
.
├── AGENTS.md              # 双 AI（Antigravity + Codex）协作规范与安全红线
├── HANDOVER.md            # 线上架构、9 个插件清单、第三方补丁台账与待办
├── plugins/               # 9 个线上插件的无损明文源码（含本地补丁与各自 LICENSE）
├── config-templates/      # 脱敏后的 AstrBot / SnowLuma 配置模板与 personas.json
├── deploy/                # Docker Compose、Dockerfile、运行时依赖与恢复脚本
└── scripts/               # 零硬编码的本机 SSH 隧道、远程执行、无损快照导出与校验脚本
```

本仓库**不包含**聊天记录、长期记忆数据库、知识库、附件缓存、AstrBot 插件市场缓存（`plugins.json`）、QQ/微信/B站登录态、OAuth 凭据、API Key、语音 Voice ID 或服务器 SSH 私钥。

## 恢复到新 Linux 服务器

准备 Docker Engine、Docker Compose v2 与 Python 3。

> **重要（SnowLuma 离线镜像导入）**：由于 SnowLuma 上游仓库与 Docker Hub 已转为 Private，恢复到新服务器前，必须先将离线备份的镜像包传至新服务器并导入本地 Docker（`deploy/compose.yml` 已配置 `image: lumi-local/snowluma:2.4.0` 与 `pull_policy: never`）：
>
> ```sh
> sha256sum -c SHA256SUMS
> docker load -i snowluma-2.4.0-9b035551e861.tar.gz
> ```

导入 SnowLuma 镜像后，进入 `deploy/` 目录执行：

```sh
cd deploy
python3 prepare.py
docker compose build astrbot
docker compose up -d
```

首次启动生成 `data_v4.db` 后，恢复人设：

```sh
docker compose stop astrbot
sudo python3 restore_personas.py
docker compose start astrbot
```

在自己电脑建立 SSH 管理隧道（替换 `YOUR_SERVER`）：

```sh
ssh -N -L 16185:127.0.0.1:6185 -L 15099:127.0.0.1:5099 -L 16081:127.0.0.1:6081 ubuntu@YOUR_SERVER
```

访问：
- AstrBot 管理台：`http://127.0.0.1:16185/`（初始随机密码保存在仅本机可读的 `deploy/runtime/local-credentials.txt`，首次登录按提示修改）
- SnowLuma 配置：`http://127.0.0.1:15099/`
- SnowLuma QQ 桌面：`http://127.0.0.1:16081/`

### 恢复后必须重新配置的凭据

1. **AstrBot 服务商**：补全各 provider 与 `provider_sources[].key` 的 API Key；重新绑定微信。
2. **Codex OAuth 插件**：重新授权 OAuth 登录；普通对话保持 `gpt-6.1-sol` + Medium。
3. **Breeze 语音插件**：重新填写 `api_key` 与 `voice_id`。
4. **B站插件**：重新登录（原 `SESSDATA`、`BILI_JCT`、`BUVID3`、`BUVID4`、`DEDE_USER_ID`、`REFRESH_TOKEN` 均已清空）。
5. **SnowLuma**：登录 QQ 并确认反向 WS 指向 `ws://astrbot:6199/ws`（`prepare.py` 已自动生成配对 `accessToken` 与 `ws_reverse_token`）。
6. **白名单与人设**：核对管理员 ID、群白名单与人设绑定（`qq-napcat` 为历史内部平台名，保留以兼容既有白名单）。

建议先在私聊验证普通聊天、看图、生图、B站解析、Steam 查价与 `/语音`，再开放群聊。

## 本机日常运维（Windows）

1. 复制 `scripts/server.example.json` 为 `.local/server.json` 并填入本机服务器 IP 与 SSH 密钥路径（`.local/` 已被 `.gitignore` 严格排除）。
2. 双击 `scripts/start_tunnels.cmd` 开启三条管理隧道（不会重启服务器或 QQ）。
3. 同步最新线上快照并跑全量无损/脱敏校验：
   ```powershell
   python scripts/export_snapshot.py
   ```
4. 仅运行本地离线校验（提交前必跑）：
   ```powershell
   python scripts/verify_snapshot.py
   ```
