# Lumi 养成计划

> 一个面向 **QQ / 微信** 的可复现 AI 聊天机器人工程仓库：包含自研插件、脱敏配置模板、2C4G 低配服务器护栏方案，以及双 AI 协作运维工具链。

当前线上组合：**AstrBot `v4.30.4`** + **LuckyLilliaBot (`llbot`) `9.0.13`**（无头纯协议 OneBot v11 反向 WebSocket），稳定运行于 **2 vCPU / 4 GiB RAM 日本云服务器**。

---

## 核心特性

- **轻量稳定 QQ 接入**：采用 LuckyLilliaBot 无头纯协议模式（`NTQQ_MODE=direct` + Cloudflare 签名线路），常驻内存仅约 `120~160 MiB`，自带健康检查与断线重连。
- **多模态与实用技能**：
  - **智能对话与兜底**：主对话接入多模态模型（支持识图与工具调用），并配置轻量模型自动回退（`fallback_provider_ids`），降低上游波动导致的硬报错。
  - **自研极轻量 B 站看视频插件（`astrbot_plugin_lumi_bili_reader`）**：专为 2C4G 海外机房打造，识别群聊/私聊中的 BV 号、短链与 QQ 分享卡片；融合「字幕 / B站 AI 总结 + 海外 CDN 免费语音转写 + 免全量下载 HTTP 关键帧抽取 + 热评 Top 5」，让模型同时看懂画面与口播。
  - **丰富生态扩展**：集成长期记忆（LivingMemory）、表情包管理（Meme Manager）、文生图、联网搜索、Steam 查价（小黑盒）与自研语音合成（`astrbot_plugin_lumi_breeze`）。
- **2C4G 服务器工程护栏**：全容器配置内存/CPU/PID 上限与 `json-file` 日志轮转，配套宿主机 `journald` / `Swap` 调优与专属检查清单（详见 [docs/SERVER_2C4G_OPTIMIZATION.md](docs/SERVER_2C4G_OPTIMIZATION.md)）。
- **安全公开与双 AI 协作**：所有源码与脱敏模板明文追踪、零硬编码凭据；提交前通过 [scripts/verify_snapshot.py](scripts/verify_snapshot.py) 执行语法、JSON、Schema 与敏感信息离线全检。

---

## 仓库结构

```text
.
├── AGENTS.md                 # 双 AI（Antigravity + Codex）协作规范、安全红线与 2C4G 资源守则
├── HANDOVER.md               # 线上架构、插件台账、第三方补丁清单与运维交接文档
├── docs/
│   ├── OPS_LOG.md            # 线上排障、升级与架构演进时间线
│   └── SERVER_2C4G_OPTIMIZATION.md  # 2C4G 日本云服务器容量评估与优化验收方案
├── .agents/skills/
│   └── server-2c4g-guard/    # 面向 2C4G 变更前的防错护栏 Skill
├── plugins/                  # 自研插件与线上插件快照（无损明文源码，含各自 LICENSE）
├── config-templates/         # 精准脱敏后的 AstrBot / 协议端配置模板与 personas.json
├── deploy/                   # Docker Compose、Dockerfile、运行时依赖与人设恢复脚本
└── scripts/                  # 零硬编码的本机 SSH 隧道、远程执行、快照导出与安全校验脚本
```

### 自研插件一览

| 插件目录 | 状态 | 简介 |
| --- | --- | --- |
| `plugins/astrbot_plugin_lumi_bili_reader` | 启用 | 2C4G 极轻量只读 B 站双通道看视频插件（字幕/AI 总结 + 音频转写 + HTTP Range 抽帧 + 热评） |
| `plugins/astrbot_plugin_lumi_breeze` | 启用 | Breeze 语音合成插件（支持群聊与权限控制） |
| `plugins/astrbot_plugin_lumi_gap_recovery` | 归档停用 | 早期 SnowLuma 阶段的漏消息补抓插件（迁移至 LuckyLilliaBot 后不再需要） |
| `plugins/astrbot_plugin_lumi_image` | 归档停用 | 早期 Codex OAuth 生图插件（已由 `gemini_image_generation` 接管） |

> **隐私与安全边界**：本仓库**不包含**聊天记录、长期记忆数据库、知识库、附件缓存、插件市场缓存、QQ / 微信 / B站登录态、OAuth 凭据、API Key、语音 Voice ID、服务器 IP 或 SSH 私钥。

---

## 快速部署 / 恢复到新 Linux 服务器

准备 **Docker Engine**、**Docker Compose v2** 与 **Python 3**（推荐 2C4G 及以上 Linux 主机）。

### 1. 生成运行目录与配对凭据

```sh
cd deploy
python3 prepare.py
```

`prepare.py` 会在 `deploy/runtime/` 下生成运行目录，并将自动生成的 AstrBot 初始随机密码与 OneBot 反向 WS Token 写入仅本机可读的 `deploy/runtime/local-credentials.txt`。

### 2. 配置 LuckyLilliaBot 环境变量与启动容器

将 `deploy/runtime/local-credentials.txt` 中的 `ws_reverse_token` 填入环境变量（或同目录 `.env`）并启动服务：

```sh
export ONEBOT_WS_REVERSE_TOKEN="<你的配对 Token>"
# 可选：填写用于快速自动登录的 QQ 号
# export NTQQ_ACCOUNT="<你的 QQ 号>"

docker compose build astrbot
docker compose up -d
```

> LuckyLilliaBot 首次启动需要放入有效的 `auth_token.txt`（置于 `deploy/runtime/llbot/auth_token.txt`），再进入 WebUI 完成首次扫码登录；登录成功后会话将自动持久化。

### 3. 恢复人设

待 AstrBot 首次启动并生成 `data_v4.db` 后，导入人设模板：

```sh
docker compose stop astrbot
sudo python3 restore_personas.py
docker compose start astrbot
```

### 4. 通过 SSH 隧道访问管理后台

管理端口默认仅绑定在宿主机 `127.0.0.1`，在本地终端建立 SSH 转发（替换 `YOUR_SERVER`）：

```sh
ssh -N -L 16185:127.0.0.1:6185 -L 13080:127.0.0.1:3080 ubuntu@YOUR_SERVER
```

- **AstrBot 管理台**：`http://127.0.0.1:16185/`（首次登录密码见 `deploy/runtime/local-credentials.txt`，登录后请立即修改）
- **LuckyLilliaBot WebUI**：`http://127.0.0.1:13080/`

### 5. 恢复后需补全的凭据与核对项

1. **模型服务商**：在 AstrBot 后台补全各模型 API Key / OAuth 授权，确认 `fallback_provider_ids` 可用；如需微信通道则重新扫码绑定。
2. **QQ 协议端**：在 LuckyLilliaBot WebUI 登录 QQ，确认 OneBot v11 反向 WS 指向 `ws://astrbot:6199/ws` 且 Token 与 AstrBot 一致。
3. **插件凭据**：按需补填硅基流动 API Key（生图 / B站音频转写）、B站 Cookie（`SESSDATA` / `bili_jct` / `buvid3`）、Breeze 语音 `api_key` 与 `voice_id`。
4. **权限与白名单**：核对管理员 ID、群白名单与人设绑定（`qq-napcat` 为历史内部平台 ID，保留以兼容既有白名单）。

> 建议先在私聊验证**普通对话、识图、生图、B 站视频解析、Steam 查价与语音合成**，全部正常后再开放群聊。

<details>
<summary>关于已归档的 SnowLuma 冷备配置（仅回滚参考）</summary>

`deploy/compose.yml` 中仍以 `profiles: ["snowluma-legacy"]` 保留了历史 SnowLuma 2.4.0 定义。由于其上游仓库与 Docker Hub 已转为 Private，如需极特殊情况下的冷备回滚，需先手动导入离线归档镜像（`docker load -i snowluma-2.4.0-9b035551e861.tar.gz`），再使用 `--profile snowluma-legacy` 启动。

</details>

---

## 本机日常运维（Windows）

1. 复制 [scripts/server.example.json](scripts/server.example.json) 为 `.local/server.json`，填入本机服务器地址与 SSH 密钥路径（`.local/` 已被 `.gitignore` 严格排除）。
2. 双击 `scripts/start_tunnels.cmd` 一键拉起管理隧道（默认仅开启 `llbot` `13080` 与 `astrbot` `16185`，不重启远程服务）。
3. 远程执行只读排查或维护脚本：
   ```powershell
   python scripts/remote_exec.py path/to/script.sh
   ```
4. 从线上导出最新无损快照并自动脱敏校验（不重启容器）：
   ```powershell
   python scripts/export_snapshot.py
   ```
5. 每次提交前运行本地离线安全与语法校验（必须输出 `ALL_CHECKS_PASSED`）：
   ```powershell
   python scripts/verify_snapshot.py
   ```
