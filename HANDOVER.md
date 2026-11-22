# HANDOVER.md — Lumi 线上架构、补丁清单与运维交接

> 更新日期：2026-11-22

## 1. 当前线上架构（日本 2C4G 云服务器）

- **运行形态**：Docker 双容器（均监听宿主机 `127.0.0.1` 管理端口，经本机 SSH 隧道访问）：
  - **`astrbot`**（AstrBot 4.29.4，镜像固定摘要 `soulter/astrbot@sha256:72f341f0ffcf6621ef820277642c5d63955f7beeac3683433ce09cac96379c78`）
    - 宿主机数据卷：`/home/ubuntu/astrbot/data` -> `/AstrBot/data`
    - 管理端口：`127.0.0.1:6185`（本机映射 `16185`）
    - 持久化工具：`/AstrBot/data/bin/yt-dlp`、`/AstrBot/data/bin/agy`（`1.5.14`，供 `astrbot_plugin_antigravity_acp` 调用）；重建镜像时 `deploy/Dockerfile.astrbot` 亦预装 `yt-dlp` 至 `/usr/local/bin/yt-dlp`，镜像内置 `ffmpeg 7.1.5`
  - **`snowluma-trial`**（SnowLuma 2.4.0，原上游摘要 `motricseven7/snowluma@sha256:9b035551e8615a20d8367601a6a61c641796d9ed870f5501830f045b68f74667`，已锁定本地标签 `lumi-local/snowluma:2.4.0`）
    - **⚠️ 上游已 Private / Docker Hub 不可拉取**：严禁执行 `docker image prune -a` / `docker system prune -a` / `docker rmi` / `docker pull motricseven7/snowluma`。
    - 离线镜像冷备（双地保存，均经 SHA256 校验）：
      - 线上宿主机：`/home/ubuntu/backups/snowluma-archive/snowluma-2.4.0-9b035551e861.tar.gz`（含 `SHA256SUMS` 与 `snowluma-2.4.0-image-inspect.json`，只读权限 `444`）
      - 本机 PC 副本：`.local/backups/snowluma/`（由 `scripts/backup_snowluma_image.py` 拉取并校验，`.gitignore` 排除）
    - 命名卷：`lumi-snowluma-config`、`lumi-snowluma-qq`、`lumi-snowluma-data`
    - 管理端口：WebUI `127.0.0.1:5099`（本机 `15099`）、noVNC QQ 桌面 `127.0.0.1:6081`（本机 `16081`）
    - 通信方式：OneBot v11 反向 WebSocket 客户端连 `ws://astrbot:6199/ws`
- **已清理历史组件**：NapCat 与旧 `lumi-recovery` 已于 2026-11-06 移除；AstrBot 内保留历史平台 ID `qq-napcat` 仅用于兼容既有群白名单，不代表部署 NapCat。
- **在线平台与模型**：
  - 平台：`qq-napcat`（`aiocqhttp`）、`weixin_personal_joux`（`weixin_oc`）
  - 主对话模型：`oauth_plug_openai_codex/gpt-6.1-sol`（Medium reasoning effort）
  - 向量模型：`siliconflow_bge_m3` / `openai_embeddingsiliconflow_bge_m3`；辅助模型：`deepseek/deepseek-flash`
- **人设**：`data_v4.db` 内含 `default` 与 `Lumi`（2335 字符，最后更新 2026-11-03），已导出至 `config-templates/astrbot/personas.json`。

## 2. 线上插件清单（共 9 个）

| 插件目录 | 来源 | 版本 | 说明 / 定制状态 |
| --- | --- | --- | --- |
| `astrbot_plugin_lumi_image` | 自研 | 1.0.1 | Lumi 生图插件（166 行，含异常定位日志与安全失败提示） |
| `astrbot_plugin_lumi_breeze` | 自研 | v0.1.0 | Breeze 语音合成插件（含群聊与权限支持） |
| `astrbot_plugin_codex_oauth_plug` | 第三方 | v0.4.2 | **含本地补丁**（见第 3 节） |
| `astrbot_plugin_bilibili_ai_bot` | 第三方 | 1.7.3 | **含本地补丁**（见第 3 节） |
| `astrbot_plugin_livingmemory` | 第三方 | 2.9.0 | 长期记忆插件（2026-11-22 已修复 `identity_aliases` 换行符） |
| `astrbot_plugin_self_learning` | 第三方 | 4.7.2 | 自学习与人物画像插件 |
| `astrbot_plugin_meme_manager` | 第三方 | 5.3.3 | 表情包管理插件 |
| `astrbot_plugin_anysearch` | 第三方 | v0.3 | 联网搜索插件 |
| `astrbot_plugin_steam_price_heybox` | 第三方 | 1.3.0 | 2026-11-22 新增，Steam 价格查询（小黑盒） |

## 3. 第三方插件本地定制补丁清单（升级前必读）

升级以下插件前，必须对比并重新合入这些本地补丁，避免覆盖线上已修复的问题：

### 3.1 `astrbot_plugin_codex_oauth_plug`
- **`oauth_plug_openai_codex/openai_oauth_sse.py` & `provider.py`**：
  - 为 `iter_json_sse_text` 和 `_parse_backend_response` 增加可选参数 `max_event_bytes`；
  - 仅在生图请求 `_request_image_backend` 中将单条 SSE 事件上限放宽至 `36 * 1024 * 1024`（36 MiB，兼容 Base64 大图），保持普通对话 4 MiB 上限不变。
- **`oauth_plug_openai_codex/provider.py`**：
  - 在 `generate_image` 中移除向图片接口透传 `reasoning: {"effort": "medium"}`（避免 OAuth 图片后端报复杂度参数不兼容；普通聊天仍保留 Medium）；
  - 将 `invalid_value`、`image_generation_user_error` 加入安全错误白名单；
  - 响应失败时通过 `_compact_backend_error(event)` 提取 `reason` 并挂在 `failure.backend_reason`，供 `astrbot_plugin_lumi_image` 展示可读中文原因。

### 3.2 `astrbot_plugin_bilibili_ai_bot`
- **`core/tools.py`**：
  - 强制只读工具集：仅向 LLM 注册 `RecallBiliTool`、`ParseBiliShareTool`、`SearchBilibiliTool`、`WatchVideoTool`，屏蔽点赞/投币/收藏/关注/评论等写操作工具。
- **`core/share.py` & `_conf_schema.json`**：
  - 新增配置项 `LUMI_AUTO_READ_VIDEO`（bool，默认 `true`），分享视频时自动走字幕/抽帧视觉分析（240s 超时保护）；
  - 修复 `_handle_bili_share` / `_send_shared_video` 变量作用域问题，将分析摘要写回 `share_record["watched_summary"]`；
  - 元数据记录显式标记 `content_analyzed=False, analysis_basis="metadata"`。
- **`core/video.py` & `core/vision.py`**：
  - 判断已分析缓存时严格要求 `content_analyzed is True`；
  - 在 `vision.py` 中将多模态 `content_parts` 拆分为 AstrBot 所需的纯文本 `prompt` + `image_urls` 列表。
- **`core/utils.py`**：
  - 将 `/AstrBot/data/bin` 加入 `yt-dlp` 搜索目录列表，适配持久化挂载路径。

## 4. 本机运维与快照脚本

本机配置保存在 `.local/server.json`（已 `.gitignore`，模板见 `scripts/server.example.json`）。

- **一键开启管理隧道（Windows）**：双击 `scripts/start_tunnels.cmd`（或运行 `scripts/start_tunnels.ps1`）
  - AstrBot：`http://127.0.0.1:16185/`
  - SnowLuma WebUI：`http://127.0.0.1:15099/`
  - SnowLuma noVNC：`http://127.0.0.1:16081/`
- **远程执行只读/维护脚本**：
  ```powershell
  python scripts/remote_exec.py path/to/script.sh
  python scripts/remote_exec.py -c "sudo docker ps"
  ```
- **从线上拉取最新无损快照（自动脱敏 + 全量校验，不重启容器）**：
  ```powershell
  python scripts/export_snapshot.py
  ```
- **本地离线安全与语法校验**：
  ```powershell
  python scripts/verify_snapshot.py
  ```

## 5. 已知待跟进事项

1. **【已修，待后台重载】`astrbot_plugin_livingmemory` 的 `identity_aliases` 换行符修复**：
   - 已于 2026-11-22 备份（`/home/ubuntu/astrbot/data/backups/livingmemory-aliases-20261122-222233`）并原子修复线上及仓库模板的 `access_control.identity_aliases`，将两条映射拆分为两行以匹配 `core/memory_scope.py` 的 `splitlines()` 解析。
   - 因未重启 `astrbot` 容器，如需立即生效，请在 AstrBot WebUI 中对 `astrbot_plugin_livingmemory` 点击一次「重载插件」（不影响 QQ/微信在线态）。
2. **宿主机历史备份残留（非紧急）**：
   - 日本服务器上仍存在已退出的旧容器 `astrbot-before-20261104`、`snowluma-trial-before-20261104` 以及目录 `/home/ubuntu/lumi-update-20261104`（当前磁盘仅占用 19G / 77G，可留待后续确认后再清理）。
3. **内存与 Swap 配置**：
   - 服务器为 2C4G，已于 2026-11-22 在线开启持久化 **2 GiB Swap**（`/swapfile`，写入 `/etc/fstab`，`vm.swappiness=10` 持久化至 `/etc/sysctl.d/99-lumi-swap.conf`），防止突发内存峰值触发 OOM 误杀 `snowluma-trial` 或 `astrbot`。
4. **待同步第 10 个插件（`astrbot_plugin_antigravity_acp` v0.7.4）**：
   - 线上已安装该插件并已将 `command` 设为 `/AstrBot/data/bin/agy`、`max_concurrent=1`、`max_sessions=3`（备份位于 `/home/ubuntu/astrbot/data/backups/antigravity-acp-setup-20261122-230837`）。
   - 待在 AstrBot WebUI 重载插件、完成官方登录并启用 `Gemini 4 Neon` 后，运行 `python scripts/export_snapshot.py` 即可同步进仓库。
