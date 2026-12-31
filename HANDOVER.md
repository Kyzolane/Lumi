# HANDOVER.md — Lumi 线上架构、补丁清单与运维交接

> 更新日期：2026-12-31（详细排障与变更时间线见 [docs/OPS_LOG.md](docs/OPS_LOG.md)）

## 1. 当前线上架构（日本 2C4G 云服务器）

- **运行形态**：Docker 双主力容器（均监听宿主机 `127.0.0.1` 管理端口，经本机 SSH 隧道访问）：
  - **`astrbot`**（AstrBot 4.30.4，镜像 `soulter/astrbot:v4.30.4`，摘要 `sha256:1817dcfcb89298feb7372c1e0727f55156d2ac05161811df38e009465eb91b3d`；旧版 4.29.4 镜像本地保留标签 `lumi-local/astrbot:v4.29.4-backup`）
    - 宿主机数据卷：`/home/ubuntu/astrbot/data` -> `/AstrBot/data`
    - 管理端口：`127.0.0.1:6185`（本机映射 `16185`）
    - 持久化工具：`/AstrBot/data/bin/yt-dlp`、`/AstrBot/data/bin/agy`（`1.5.14`，供 `astrbot_plugin_antigravity_acp` 调用）；重建镜像时 `deploy/Dockerfile.astrbot` 亦预装 `yt-dlp` 至 `/usr/local/bin/yt-dlp`，镜像内置 `ffmpeg 7.1.5`
  - **`llbot`**（LuckyLilliaBot `9.0.13`，镜像 `linyuchen/llbot:latest`，`Node 24 Alpine`，2026-12-15 上线替代 SnowLuma）
    - 编排与数据目录：`/home/ubuntu/llbot/docker-compose.yml`、`/home/ubuntu/llbot/data` -> `/app/llbot/data`（内含 `auth_token.txt`、`webui_token.txt` 与持久化登录态 `qq-session-*.json`）
    - 运行模式：无头纯协议 `NTQQ_MODE=direct`、`NTQQ_PROTOCOL=linux`、`NTQQ_SIGN_CDN=cf`（日本节点直连 Cloudflare 边缘节点 ~13ms）；常驻内存仅约 `158 MiB`（较 SnowLuma 释放约 `850 MiB` 内存与 Swap）
    - 已装插件：`@luckylillia-dev/plugin-nt-protocol@1.1.9`、`@luckylillia-dev/plugin-onebot11@1.3.0`、`@luckylillia-dev/plugin-ffmpeg@1.1.5`
    - 管理端口：WebUI `127.0.0.1:3080`（本机映射 `13080`，密码存于本机 `.local/llbot_webui_token.txt`，不入 Git）
    - 通信方式：同处 `astrbot_astrbot_network`，OneBot v11 反向 WebSocket 客户端直连 `ws://astrbot:6199/ws`
  - **SnowLuma 绝版冷备（已下线清理运行容器与旧卷，仅留绝版镜像归档）**：
    - 2026-12-15 已彻底移除 `snowluma-trial` / `snowluma-trial-before-20261104` 容器、`lumi-snowluma-*` 旧卷与 `/home/ubuntu/lumi-update-20261104`。
    - **⚠️ 上游已 Private / Docker Hub 不可拉取**：按仓库红线继续保留本地标签 `lumi-local/snowluma:2.4.0`（`9b035551e861`）与双地只读离线冷备（`/home/ubuntu/backups/snowluma-archive/`、`698M`，及本机 `.local/backups/snowluma/`），严禁执行 `docker image prune -a` / `docker system prune -a` / `docker rmi lumi-local/snowluma:2.4.0`。
- **已清理历史组件**：NapCat 与旧 `lumi-recovery` 已于 2026-11-06 移除；AstrBot 内保留历史平台 ID `qq-napcat` 仅用于兼容既有群白名单，不代表部署 NapCat。
- **在线平台与模型**：
  - 平台：`qq-napcat`（`aiocqhttp`）、`weixin_personal_joux`（`weixin_oc`）
  - 主对话模型：`agy_setup_6c7c6013dbe6`（**Gemini 4 Neon**，`thought_level: low`，经 `astrbot_plugin_antigravity_acp` 调用 `/AstrBot/data/bin/agy`，已开 `text` + `image` + `tool_use`，`max_concurrent=1`）
  - 生图渠道：`astrbot_plugin_gemini_image_generation`（硅基流动 `Qwen/Qwen-Image`，旧 `astrbot_plugin_lumi_image` 已禁用）
  - 向量与辅助模型：`siliconflow_bge_m3`（`BAAI/bge-m3`，1024 维，2026-12-16 已更新有效 Key 并修复 401，冗余空项 `openai_embeddingsiliconflow_bge_m3` 已清理）、`deepseek/deepseek-flash`（GPT/Codex 订阅已停用，`oauth_plug_openai_codex/gpt-6.1-sol` 已下线）
- **人设**：`data_v4.db` 内含 `default` 与 `Lumi`（2026-12-05 用户已在 AstrBot 后台按“真实社交敬称 + 察觉自嘲低落不顺着自贬接梗”微调；待下次 `export_snapshot.py` 同步回 `config-templates/astrbot/personas.json`）。

## 2. 线上插件清单（共 16 个，其中 13 个启用、3 个禁用）

| 插件目录 | 来源 | 版本 | 说明 / 定制状态 |
| --- | --- | --- | --- |
| `astrbot_plugin_lumi_mention_follow` | 自研 | v0.1.0 | 2026-12-31 新增，以 `priority=2000` 介于 `lumi_qq_face` 与 `Heartflow` 之间，按 `(群会话, 发送者ID)` 静默维护 60s 单独 `@Lumi` / 单独喊 `lumi` 跟进窗口（防跨人误抢，支持后续纯文字/图片/语音/QQ表情直达主模型，并在 `on_llm_request` 注入上下文提醒；替代会跨人误抢且忽略纯图的 AstrBot 内置 `empty_mention_waiting`） |
| `astrbot_plugin_lumi_qq_face` | 自研 | v0.1.0 | 2026-12-21 新增，以 `priority=sys.maxsize` 将 QQ 官方表情（292 条 NTQQ `sysface` + 165 条 QQ Emoji）与商城表情（`mface`）实时转为 `[QQ表情:名称]`，同时覆盖当前消息、引用 `Reply`、群聊上下文、心流与长期记忆（替换存在优先级/引用缺陷的社区版 `qq_face_to_text`） |
| `astrbot_plugin_Heartflow` | 第三方 | 2.5.0 | **含本地补丁**（见 3.4）；2026-12-16 新增，基于 `deepseek/deepseek-flash` 五维评分的群聊心流意图判断（已启用群白名单，关闭原生 `active_reply`） |
| `astrbot_plugin_lumi_bili_reader` | 自研 | v0.1.0 | 2026-12-15 新增，专为 2C4G 日本机房设计的极轻量只读 B 站双通道看视频插件（群聊/私聊链接与分享卡片自动解析：字幕/AI总结 + 海外 CDN 免费 SenseVoiceSmall 音频转写 + 免全量下载 HTTP 抽帧 4~6 张 + 热评 Top 5），替代 `bilibili_ai_bot` |
| `astrbot_plugin_lumi_gap_recovery` | 自研 | v0.1.0 | **已禁用**（2026-12-15 迁至 LuckyLilliaBot 后不再需要 SnowLuma 补漏插件） |
| `astrbot_plugin_antigravity_acp` | 第三方 | 0.15.2 | 2026-12-14 升级至 0.15.2（原生内置近期历史图片窗口，已替代旧 `0.7.4` `media.py` 补丁）；经官方 `agy` ACP 接入 Gemini 4 Neon（`low` 档、`max_concurrent=2`、已开工具与识图） |
| `astrbot_plugin_gemini_image_generation` | 第三方 | v4.2.1 | 2026-12-15 随 AstrBot 升级至 `v4.30.4` 后重装至 `v4.2.1`，已从官方 PyPI 补齐 `opencv-python-headless` / `scipy` / `scikit-image` / `aiohttp-socks` 依赖（配硅基流动 `Qwen/Qwen-Image`） |
| `astrbot_plugin_steam_price_heybox` | 第三方 | 1.3.0 | 2026-11-22 新增，Steam 价格查询（小黑盒） |
| `astrbot_plugin_lumi_breeze` | 自研 | v0.1.0 | Breeze 语音合成插件（含群聊与权限支持） |
| `astrbot_plugin_bilibili_ai_bot` | 第三方 | 2.3.3 | 2026-12-14 升级至 2.3.3（目录重构，原 1.7.3 本地只读补丁已被覆盖，待核查工具权限与 `yt-dlp` 路径） |
| `astrbot_plugin_livingmemory` | 第三方 | 2.9.0 | 长期记忆插件（绑定 `agy_setup_6c7c6013dbe6`；已为心流白名单群开启 `isolated_sessions` 双向独立记忆空间，补齐熟人群友 `identity_aliases`，启用 `enable_memorize_tool` / `enable_forget_tool`，保持 `enable_full_group_capture=false`） |
| `astrbot_plugin_meme_manager` | 第三方 | 5.3.3 | 表情包管理插件（内置 `official-001` 398 张图） |
| `astrbot_plugin_anysearch` | 第三方 | v0.3 | 联网搜索插件 |
| `astrbot_plugin_self_learning` | 第三方 | 4.7.2 | **已禁用**（2026-12-10，因 `enable_llm_hooks=false` 零注入效果且后台空转刷日志） |
| `astrbot_plugin_lumi_image` | 自研 | 1.0.1 | **已禁用**（2026-11-23，因 Codex 订阅停用，由 `gemini_image_generation` 接管） |
| `astrbot_plugin_codex_oauth_plug` | 第三方 | v0.4.2 | **含本地补丁**（见第 3 节）；Codex 订阅已停用，当前不再作为主力 |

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

### 3.3 `astrbot_plugin_antigravity_acp`（已由上游 0.15.2 原生吸收）
- 2026-12-14 曾对 `0.7.4` 的 `agy_provider/media.py` 打历史图片预算淘汰补丁（原文件备份于 `/home/ubuntu/astrbot/data/backups/agy_provider_media.py.20261214_133015.bak`）；同日插件升级至 `0.15.2` 后，上游已原生内置 `keep_recent_image_turns`（默认保留最近 2 轮），不再需要维护该本地补丁。

### 3.4 `astrbot_plugin_Heartflow`（2.5.0）
- **`main.py`（`_judge_with_llm` & `on_group_message`）**：
  - **背景**：上游默认将 Lumi 完整人设置于 System Prompt 顶部，并将群聊历史以 `user`/`assistant` 多轮对话形式传给小模型，导致 `deepseek/deepseek-flash` 频繁入戏直接以 Lumi 口吻聊天，触发 `小参数模型返回JSON解析失败` 警告、多次重试甚至偶发超时放弃；此外严格评分后对非 `@` 点名呼唤（如句中叫 Lumi）打分偏低且拦截日志默认为 `DEBUG` 不可见。
  - **补丁**：
    1. 将 System Prompt 首尾加严为「只输出 JSON 的后台评分器」、用 `<persona_reference>` 框定角色参考，并将近期群聊历史展平为只读文本块放入用户消息（传 `contexts=[]`，保留 `image_urls` 不变）；原文件备份于 `/home/ubuntu/astrbot/data/backups/heartflow_main.py.20261216_194540.bak`。
    2. 补充点名呼唤评分规则（直接点名/呼唤/向 Lumi 提问下指令时，`relevance`/`willingness`/`social` 给 8-10 分），并将 `心流判断不通过` 日志级别从 `DEBUG` 调整为 `INFO` 便于观察；本次变更前备份于 `/home/ubuntu/astrbot/data/backups/wake-heartflow-20261216_214437/`。

## 4. 本机运维与快照脚本

本机配置保存在 `.local/server.json`（已 `.gitignore`，模板见 `scripts/server.example.json`）。

- **一键开启管理隧道（Windows）**：双击 `scripts/start_tunnels.cmd`（或运行 `scripts/start_tunnels.ps1`，默认仅拉起 `llbot` 与 `astrbot`）
  - LuckyLilliaBot WebUI：`http://127.0.0.1:13080/`
  - AstrBot：`http://127.0.0.1:16185/`
  - SnowLuma 隧道已从默认启动移除（如冷备回滚需临时启用，可手动运行 `python scripts/tunnel.py snowluma` / `snowluma_webui`）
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

1. **待同步最新线上快照入 Git**：
   - 自 2026-11-22 快照后，线上新增了 `astrbot_plugin_antigravity_acp`（0.7.4）与 `astrbot_plugin_gemini_image_generation`（v4.1.1），禁用了 `astrbot_plugin_lumi_image`，迁移了 `livingmemory` / `bilibili_ai_bot` / `self_learning` 至 Gemini 4 Neon，并于 2026-12-05 微调了 `Lumi` 人格；待运行 `python scripts/export_snapshot.py` 同步进仓库。
2. **可选优化与清理项**：
   - `cmd_config.json` 中 `provider_ltm_settings.image_caption_provider_id` 若仍残留旧 `oauth_plug_openai_codex/gpt-6.1-sol`，可改绑或清理（注意修改 `cmd_config.json` 须先 `docker stop astrbot` 再落盘启动，避免关机回写覆盖）。
   - 后续如接入群聊免 @ 读空气插件（候选：`group_chat_plus` 或 `angel_heart`），判断模型务必指向 `deepseek/deepseek-flash` 并关闭官方自带主动回复。
   - 磨合 1～2 周后，可对 `Lumi` 人格提示词（目前 ~2335 字）做一次去重精简重构。
3. **2C4G 容器护栏与资源状态（2026-12-15 已落地，详见 `docs/SERVER_2C4G_OPTIMIZATION.md`）**：
   - 三主力容器均已开启资源上限与 `json-file` 日志轮转（`10m × 3`）：`astrbot`（`2048m / 1.5 CPU`）、`llbot`（`768m / 0.75 CPU`）、`piik`（`256m / 0.5 CPU`）；宿主机 `systemd-journald` 封顶 `200M / 14day`，`vm.swappiness=10` + `vm.vfs_cache_pressure=50`；当前磁盘占用 `19G / 77G`（余量 59G），物理可用内存 `2.8 GiB`。
4. **内存与 Swap 配置**：
   - 服务器为 2C4G，已于 2026-11-22 在线开启持久化 **2 GiB Swap**（`/swapfile`，写入 `/etc/fstab`，`vm.swappiness=10` 持久化至 `/etc/sysctl.d/99-lumi-swap.conf`），防止突发内存峰值触发 OOM 误杀 `snowluma-trial` 或 `astrbot`。
