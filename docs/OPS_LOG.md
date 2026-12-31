# Lumi 运维与问题排查记录（OPS_LOG）

> 本文件按时间顺序记录 Lumi 线上变更、故障排查根因、实机验证结论与经验教训，供后续新对话（Antigravity / Codex）在上下文压缩或跨会话接力时快速恢复完整背景。
> 严禁在此文件记录任何真实 API Key、OAuth Token、Cookie、密码或服务器 IP。

---

## 2026-12-31｜自研群聊单独 `@` 跟进唤醒插件 `astrbot_plugin_lumi_mention_follow`（v0.1.0）上线

- **现象**：群聊中群友先发单独一条 `@Lumi`，紧接着再发一句正文（如「想你了」）时，Lumi 无法识别这条紧随其后的消息是在对自己说话，导致无回应。
- **根因**：
  1. 当前 `default` 与 `group_cron` 配置中 `platform_settings.empty_mention_waiting=false`；AstrBot 主链路（`internal.py`）、`GroupChatContext` 与 `Heartflow`（第 660 行）均静默跳过无文本纯 `At` 消息，上下文未留下被 `@` 记录，导致 6 秒后的正文落入 `Heartflow` 被误判为未点名（`0.43`）拦截。
  2. 核查 AstrBot v4.30.4 内置 `handle_empty_mention` 源码，发现其 `DefaultSessionFilter` 仅按 `unified_msg_origin`（整群）建键、不区分发送者（多人活跃群易被他人插话误抢），且写死跳过无文本纯图片消息，因此不适合直接启用内置选项。
- **修复与部署**：
  - 自研极轻量零依赖插件 `plugins/astrbot_plugin_lumi_mention_follow/`（`v0.1.0`）：以 `priority=2000` 运行在 `lumi_qq_face`（`sys.maxsize`）之后、`Heartflow`（`1000`）之前，按 `(群会话, 发送者ID)` 静默记录 `60s` 一次性等待窗口（上限 256 条），覆盖单独 `@Lumi` 与单独喊 `lumi`/`Lumi`（排除 `/`）。
  - 同一发送者在窗口内发出后续文字、图片、语音、视频或 QQ 表情时，直接设 `is_at_or_wake_command=True` 跳过 `Heartflow` 误拦并直达主模型，同时在 `on_llm_request` 注入一句 `<system_reminder>` 明确告知模型对方刚刚单独 `@` 了自己；若他人插话或本人改口 `@他人`/引用他人消息则不误触。
  - 通过 6 项本地单元测试与 `verify_snapshot.py` 校验，留存备份于 `/home/ubuntu/astrbot/data/backups/deploy-mention-follow-*` 并原子部署至 `/home/ubuntu/astrbot/data/plugins/astrbot_plugin_lumi_mention_follow/`；仅重启 `astrbot`（`11s` HTTP 200 就绪，不动 `llbot` 登录态），日志确认 `lumi_mention_follow`、`lumi_qq_face`、`Heartflow` 与 `aiocqhttp` 均正常就绪，宿主机物理可用内存 `2.7 GiB`（`astrbot` `284 MiB / 2 GiB`）。
- **实机验证（2026-12-31 `19:08` 群聊实测通过）**：
  - `19:08:45.662` 发送单独 `@Lumi` -> `19:08:45.665` 静默记录 `记录单独唤醒等待(at) | ttl=60s`（未发多余机械应答）；
  - `19:08:50.439`（4.8 秒后）发送无 `@` 正文「现在能否看到我说话」-> `19:08:50.442` 精准命中跟进唤醒（`delay=4.8s`），直接绕过 `Heartflow` 评分进入主模型；
  - `19:08:58.026` Lumi 自然回复「看到了，优化挺快嘛」，全程零报错、准确确认对话对象。

---

## 2026-12-21｜自研极轻量 QQ 官方表情识别插件 `astrbot_plugin_lumi_qq_face`（v0.1.0）上线

- **现象**：QQ 群聊发送官方小黄脸/超级表情（如 `[表情:119]`）时，Lumi 仅看到空白或占位符，引用纯表情消息时更直接显示 `[Empty Text]`。
- **根因**：
  1. OneBot v11 仅上报数字 `Face(id=119)`；AstrBot `aiocqhttp` 适配器未做 ID→中文映射，也未将 `Face` 拼入 `message_str`，`GroupChatContext` 仅认 `Plain | Image | Json` 导致纯表情群消息被丢弃，`core/agent_media.py` 解析纯表情引用消息退化为 `[Empty Text]`，`mface` 商城表情则直接跳过。
  2. 实测社区插件 `astrbot_plugin_qq_face_to_text` 存在三处缺陷：未设 `priority`（默认 `0` 排在 `GroupChatContext` `maxsize-2` 与 `Heartflow` `1000` 之后，群聊上下文完全收不到）、不处理 `Reply` 引用消息、且误用 `str(c)` 拼接 `message_str` 导致出现 `type=<ComponentType.Plain...>` 乱码。
- **修复与部署**：
  - 从线上 LLBot 导出 NTQQ 官方字典（289 条 `sysface` + 165 条 `emoji`），并结合实测 LLBot 原始日志补齐 `476=不是吧`、`479=不对不对`、`480=散味儿`（共 292 + 165 条），支持 `extra_face_map` 配置扩展。
  - 自研 `plugins/astrbot_plugin_lumi_qq_face/`（`v0.1.0`）：以最高优先级 `priority=sys.maxsize` 就地替换顶层与 `Reply` 内的 `Face`、恢复 `mface` 摘要、按 `aiocqhttp` 规范重建 `message_str`（兼容 `wake_prefix` 剥离），并附 `on_llm_request` 历史占位符兜底。
  - 备份并移除线上 `astrbot_plugin_qq_face_to_text`（备份于 `/home/ubuntu/astrbot/data/backups/replace-qq-face-20261221_191514/`），部署 `astrbot_plugin_lumi_qq_face` 并重启 `astrbot`（10s HTTP 200 就绪，不动 `llbot` 登录态）；日志确认加载 292+165 映射、`Heartflow` 与 `aiocqhttp` 正常重连、AGY OAuth 凭据完好。

---

## 2026-12-16｜群聊心流插件（Heartflow）入戏警告修复与白名单群定时任务路由

- **上线 Heartflow（2.5.0）并修复 `deepseek/deepseek-flash` JSON 解析警告**：
  - **现象**：日志高频出现 `[astrbot_plugin_Heartflow] [WARN] 小参数模型返回JSON解析失败 (尝试 1/4)`，模型直接以 Lumi 口吻回复群友（如“看眼缘 懂吧”“行，不问”），引发多次重试、偶发 4 次失败放弃或 30 秒超时。
  - **根因**：上游将完整长人设放在 System Prompt，并将近期群聊以 `user`/`assistant` 多轮对话传入，诱导 `deepseek-flash` 续写聊天而非输出评分 JSON。
  - **修复**：备份至 `/home/ubuntu/astrbot/data/backups/heartflow_main.py.20261216_194540.bak`，修改 `_judge_with_llm`：将评分器规则置顶置底、用 `<persona_reference>` 包裹人设参考、把近期群聊展平为只读文本块并传 `contexts=[]`（保留 `image_urls` 图文判断不变）。实测 3 条原失败样本 3/3 首次返回合法 JSON。
- **关闭原生 `active_reply` 并为白名单群开启独立 `group_cron` 定时任务配置路由**：
  - 停机备份 `cmd_config.json` 与 `data_v4.db` 至 `/home/ubuntu/astrbot/data/backups/cron-route-20261216_194853/`（`llbot` 全程未重启）。
  - 在默认配置 `cmd_config.json` 中关闭 `provider_ltm_settings.active_reply`（`enable=false`、`whitelist=[]`，移除旧主动回复白名单群），保持全局默认 `proactive_capability.add_cron_tools=false`。
  - 基于默认配置克隆新建独立配置文件 `group_cron`（仅将 `add_cron_tools` 设为 `true`），通过 `data_v4.db` `preferences`（`abconf_mapping` + `umop` `config_binding`）仅路由至当前 Heartflow 白名单群。
  - 重启 `astrbot`（10s 就绪）验收：`Heartflow 2.5.0` 初始化正常、`aiocqhttp` 重连正常、AGY OAuth 凭据完好、`SQLite PRAGMA integrity_check = ok`。
- **LivingMemory（2.9.0）群聊独立记忆空间与工具微调**：
  - 将心流白名单群加入 `access_control.allowed_ids`（替换旧主动回复测试群）并填入 `filtering_settings.isolated_sessions`，形成**双向硬隔离**的专属群聊记忆空间（私聊仍保持 `memory_scope_mode=global` 跨 QQ/微信互通，与群聊互不串台）。
  - 在 `access_control.identity_aliases` 补齐熟人群友映射，开启 `agent_tools.enable_memorize_tool` 与 `enable_forget_tool`，`enable_full_group_capture` 保持关闭以节省总结额度。
  - 从历史停用的 `astrbot_plugin_self_learning/messages.db` 找回 2026-12-04～12-05 心流白名单群 257 条完整对话，精炼为 4 条高价值长期记忆（含架构课与称呼渊源、成员画像与专属梗）备份后写入 `livingmemory.db`（`id=48~51`）并同步写入 BM25 全文索引，实测群内精准命中且与私聊完全隔离。
  - 修复 `siliconflow_bge_m3`（`BAAI/bge-m3`，1024 维）失效 Key（`401 -> HTTP 200 OK`）并移除空 Key 重复项 `openai_embeddingsiliconflow_bge_m3`；LivingMemory 后台自动完成 `id=48~51` 向量补写（`4/4`，`0` 失败），全库 `41/41` BM25 + 向量索引一致。
- **群聊纯打字点名 `lumi` 无反应排查与修复**：
  - **根因**：`wake_prefix` 仅含 `["/"]`，非 `@` 直接喊 `Lumi`/`lumi` 不走原生唤醒而落入 Heartflow；Heartflow JSON 评分器收严后对简短点名呼唤打分低于 `0.60` 阈值（`0.33～0.54`）且拦截仅记 `DEBUG` 日志。
  - **修复**：备份至 `/home/ubuntu/astrbot/data/backups/wake-heartflow-20261216_214437/`，在 `default` 与 `group_cron` 配置中将 `wake_prefix` 扩展为 `["/", "lumi", "Lumi", "LUMI"]`；同步在 Heartflow 评分提示词补入「直接点名呼唤 Lumi 给高分」规则并将拦截日志升为 `INFO`。重启 `astrbot`（9s 就绪，不动 `llbot`）后实测句中点名评分 `0.74` 通过、无意义叹气 `0.295` 拦截。

---

## 2026-12-15｜QQ 协议端由 SnowLuma 平滑迁移至 LuckyLilliaBot（LLBot 9.0.13）

- **背景**：为彻底摆脱 SnowLuma Linux 原生 hook ~1% 静默漏消息问题并降低 2C4G 服务器内存压力，决定将 QQ OneBot v11 协议端替换为官方开源的 **LuckyLilliaBot（LLBot 9.0.13）** 无头纯协议模式。
- **日本节点线路核验**：
  - 实测日本宿主机直连 `https://api-auth.luckylillia.com/v1/auth/config` 返回 `HTTP 200`，TCP 建连仅 `13ms`（`NTQQ_SIGN_CDN=cf` 直走 Cloudflare 东京边缘节点，Auth Token 校验一次通过 `512ms`）。
- **部署与切换过程（AstrBot 零重启）**：
  1. 拉取官方镜像 `linyuchen/llbot:latest`（`263MB`，`Node 24 Alpine`），在 `/home/ubuntu/llbot/` 建立独立编排，加入现有 `astrbot_astrbot_network`，挂载 `/home/ubuntu/llbot/data:/app/llbot/data:rw`，WebUI 仅监听 `127.0.0.1:3080`（本机隧道 `13080`）。
  2. 启用 3 个官方插件：`@luckylillia-dev/plugin-nt-protocol@1.1.9`（`NTQQ_MODE=direct`、`NTQQ_PROTOCOL=linux`、`NTQQ_SIGN_CDN=cf`）、`@luckylillia-dev/plugin-onebot11@1.3.0`（反向 WS 直连 `ws://astrbot:6199/ws`，复用既有 Token）、`@luckylillia-dev/plugin-ffmpeg@1.1.5`（语音/视频转码）。
  3. 安全停机 `snowluma-trial`（先 `docker update --restart=no` 再 `docker stop`，完整保留 `lumi-local/snowluma:2.4.0` 绝版镜像、命名卷及宿主机/本机双地冷备，随时可 10 秒回滚）。
  4. 用户通过本机 `http://127.0.0.1:13080/` 扫码完成登录，持久化会话文件 `qq-session-*.json` 生成，AstrBot 无需重启自动打印 `aiocqhttp(OneBot v11) 适配器已连接。`，心跳事件正常上报。
- **资源收益**：
  - `llbot` 常驻仅占 **`157.9 MiB` 内存 / `0.11%` CPU**；宿主机可用内存由 `2.0 GiB` 提升至 **`2.7 GiB`**，Swap 占用由 `942 MiB` 降至 **`98 MiB`**。
- **后续收尾**：实测私聊、群聊、图片与语音收发正常后，可在 AstrBot WebUI 禁用原 SnowLuma 过渡补漏插件 `astrbot_plugin_lumi_gap_recovery`。

### 2. AstrBot 升级至 `v4.30.4`（修复新版生图插件版本门槛）
- **背景**：`astrbot_plugin_gemini_image_generation` 新版不再支持旧版 `4.29.4`，导致 12-14 批量更新时该插件目录缺失，Lumi 提示“没有画图工具”。
- **升级与备份**：
  1. 升级前在线热备 `data_v4.db`、`cmd_config.json`、`config/`、`compose.yml` 与 `pip freeze` 至 `/home/ubuntu/astrbot/data/backups/pre-upgrade-4.30.4-20261215_150418/`，并将原 `4.29.4` 镜像保留为 `lumi-local/astrbot:v4.29.4-backup`。
  2. 将 `/home/ubuntu/astrbot/compose.yml` 固定为 `soulter/astrbot:v4.30.4`（`sha256:1817dcfcb892...`），重建容器并补齐 `/usr/local/bin/yt-dlp -> /AstrBot/data/bin/yt-dlp` 软链。
  3. 首次启动由 AstrBot 自动补齐插件依赖（`networkx` 等），`v4.30.4` WebUI 就绪，微信与全部现有插件加载正常。
- **修复 `astrbot_plugin_gemini_image_generation`（v4.2.1）加载失败**：
  - **根因**：AstrBot `cmd_config.json` 的 `pypi_index_url` 默认指向国内阿里云镜像（`https://mirrors.aliyun.com/pypi/simple/`），日本宿主机下载 `opencv-python-headless`（63.7 MB）+ `scipy` + `scikit-image` 触发 `600s` 超时（`PluginDependencyInstallError`）。
  - **处理**：终止卡住的阿里云 `pip` 子进程，保留当前核心版本约束后从官方 PyPI（`https://pypi.org/simple/`，实测 `6.5 MB/s`，16 秒装齐）安装 4 个缺失依赖并验证 `main.py` 导入通过；同步把 `scripts/start_tunnels.ps1` 默认启动精简为仅开 `llbot` + `astrbot`（停用本机 SnowLuma 隧道，保留冷备）。

### 3. 2C4G 日本云服务器全量稳定性优化（4 阶段落地）
- **文档与规范固化**：新增 [docs/SERVER_2C4G_OPTIMIZATION.md](SERVER_2C4G_OPTIMIZATION.md)、项目 Skill `.agents/skills/server-2c4g-guard/SKILL.md`，并将 2C4G 资源预算铁律写入 `AGENTS.md` 第 4 节（每次对话自动加载）。
- **实机执行与验收**（备份存于 `/home/ubuntu/astrbot/data/backups/opt-2c4g-20261215_155435/`）：
  1. 宿主机：`systemd-journald` 封顶 `200M / 14day`（`1.9G -> 179M`），持久化 `vm.vfs_cache_pressure=50`，清理 `astrbot/data/temp` 超 14 天文件 182 个（`183M -> 41M`）。
  2. 容器护栏与日志轮转：`astrbot`（`2048m / 3072m / 1.5C / 256 PIDs`）、`llbot`（`768m / 1024m / 0.75C / 128 PIDs`）、`piik`（`256m / 384m / 0.5C / 64 PIDs`），全部开启 `json-file` 日志轮转 `10m × 3`。
  3. AstrBot 与插件调优：QQ 与微信双配置均启用 `fallback_provider_ids: ["deepseek/deepseek-flash"]`、官方 `https://pypi.org/simple/` 与 `30/5/0.25/40000` 压缩参数；`gemini_image_generation` 并发降为 `2`、缓存/画廊上限 `256M`。
  4. 定向清理：移除废弃容器 `snowluma-trial` / `snowluma-trial-before-20261104`、旧卷 `lumi-snowluma-*`、旧回滚镜像 `lumi-rollback/*:20261104` 及 `/home/ubuntu/lumi-update-20261104`（按红线保留 `lumi-local/snowluma:2.4.0` 与 `/home/ubuntu/backups/snowluma-archive/` 只读离线冷备）。
- **最终结果**：磁盘由 `27G` 降至 **`19G / 77G`（余量 59G / 76%）**，内存可用 **`2.8 GiB`**（Swap `83 MiB`）；重建后 `llbot` 免扫码自动快登并重连 AstrBot，`Gemini 图像生成` / `LivingMemory` / QQ / 微信全部就绪。

### 4. 自研极轻量 B 站双通道看视频插件 `astrbot_plugin_lumi_bili_reader`（v0.1.0）
- **背景**：`astrbot_plugin_bilibili_ai_bot`（v2.3.3）依赖 `yt-dlp` 下载 480p 整段 MP4 再转码，且内置镜像全为国内节点，在日本机房对无字幕视频（如 `BV1sfCUzuEYq`）全部触发 `HTTP 403 / Requested format is not available`，且对 2C4G 过重。
- **实测突破**：
  - 日本容器直调 B 站 WBI `playurl` API 获取海外节点，带 `Range` 头的 `akamaized.net` 音频流 `1.54s` 拉完 `2.4MB`（`HTTP 206`），`upos-sz-mirrorcosov.bilivideo.com` 支持 `ffmpeg` 直接 HTTP Range 跳帧抽图（4～6 张 `768px` 关键帧仅耗时 `~2s`，零整片下载与转码）。
  - 复用硅基流动免费 `FunAudioLLM/SenseVoiceSmall` 做无字幕音频转文字，并自动识别纯 BGM 画面类视频（如 `BV1sfCUzuEYq`），自动将关键帧由 4 张提升至 6 张，同时抓取热评 Top 5，通过 AstrBot `ProviderRequest.image_urls` + `extra_user_content_parts` 一次喂给 `Gemini 4 Neon` 以 Lumi 人格自然回复。
- **部署**：已落地至仓库 `plugins/astrbot_plugin_lumi_bili_reader/` 与线上 `/home/ubuntu/astrbot/data/plugins/astrbot_plugin_lumi_bili_reader/`，支持群聊/私聊链接、短链、QQ 卡片及「刚发链接后 `@Lumi 看下这个`」自动关联，并附 `/bili_test` 管理员测试命令。

---

## 2026-12-14｜SnowLuma 漏收消息根因实锤、自研补漏插件部署与 AGY 上下文治理

### 1. 排查群 `965114687` `19:43:36` 漏收消息（实锤 SnowLuma Linux 原生 hook 竞态）
- **现象**：用户于 `19:43:36` 在群 `965114687` 发送 `@Lumi 群星最新版本游牧种田怎么玩`，Lumi 毫无反应；此前近 7 天群聊 `965114687`（600 条漏 3 次，~0.7%）与私聊 `869800068`（297 条漏 3 次，~1.0%）均有同类偶发静默漏单。
- **取证过程**：
  1. 实测用户在 `20:12:38` 发送 `12345` 后，SnowLuma `messages.db` 直接从 `seq=2382`（`19:43:06`）跳至 `seq=2384`（`20:12:38`），证实 `seq=2383` 缺失；同期 SnowLuma `DEBUG` 日志 0 记录、0 报错、0 断连。
  2. 通过 noVNC（`http://127.0.0.1:16081/`）实查容器内 Linux QQ 的 `多P` 群窗口，**容器内 QQ 已完整显示 `19:43:36` 该条消息**，直接排除了跨国网络丢包假设。
  3. 反查 SnowLuma 源码（`/app/runtime/index.mjs`）与原生 hook 库（`/app/runtime/native/snowluma-linux-x64.so`，`snowluma-linux-hook-stub/0.2.0`）：
     - Linux 版通过内存快照读取 QQ `MSFService` 的 `client message queue` 截包，遇到 QQ 线程并发修改队列（`client message queue changed` / `message changed during snapshot` / `message payload changed during snapshot`）时直接静默跳过该包；
     - `index.mjs` 仅注册 `trpc.msg.olpush.OlPushService.MsgPush` 实时推送，既不监听 `RegisterProxy` 同步通道，也无运行期 `seq` 跳号检测与补拉（`historySync` 默认关闭且仅管登录启动一次）；
     - 附带观察：容器内桌面 QQ 私聊窗口有时仅渲染 Lumi 发出的蓝气泡与文件而未渲染对方文本/图片，属同一 MSF 原生 hook 拦截消费私聊包的正常副作用，不影响 Lumi 收发。
- **根治方案（保留 SnowLuma、不动 QQ 登录态）**：
  - 核实 SnowLuma 内置只读 OneBot v11 接口 `get_group_msg_history`（支持 `message_id` 锚点 + `reverse_order=false` 向前拉取更新消息，走腾讯 `SsoGetGroupMsg`）与 `get_friend_msg_history`（无锚点走 `SsoGetRoamMsg` 直拉最新双向记录），均能拿回 SnowLuma 实时漏抓的消息（注意 `sanitizeMessageEventForApi` 会剥离 `post_type` 与 `self_id`，重注前须补齐）。
  - 自研并部署轻量插件 **`astrbot_plugin_lumi_gap_recovery`（v0.1.0）** 至仓库 `plugins/astrbot_plugin_lumi_gap_recovery/` 与线上 `/home/ubuntu/astrbot/data/plugins/astrbot_plugin_lumi_gap_recovery/`：
    - 被动记录活跃群/私聊的 `message_id` 与 `message_seq`；遇群 `seq` 跳号立即定点补拉，同时对 30 分钟活跃窗口内的会话每 20 秒低频轻扫（全局接口最小间隔 2 秒，防风控）；
    - 严防重复与旧历史重放：启动时间戳水位线、3 秒防实时竞态延迟、180 秒最大补抓年龄、排除自身消息、`message_id` + `seq` 双重 LRU 去重、群聊默认仅重注 `@Lumi` / 回复 / `/` 指令，通过 `aiocqhttp` 原生 `convert_message` + `handle_msg` 注入事件总线；提供管理员命令 `/gap_status`。
    - 已通过本地单元测试（复现 `seq=2383` 群跳号、私聊补抓、防重复、3 秒防竞态、启动前旧历史屏蔽）与 `astrbot` 容器内导入校验（`CONTAINER_IMPORT_OK: LumiGapRecovery`）。

### 2. 排查群 `965114687` `12:48:33` 触发「没token了，轻点蹬」
- **现象**：`12:48:33` 发送 `@Lumi 电子信息现在在南昌平均月薪有多少` 后，0.5 秒返回兜底报错，11 秒后自行恢复。
- **根因**：`astrbot_plugin_antigravity_acp` `turn-history-v1.sqlite3` 与 `failure-events-v1.json` 实锤：该轮 `reused=true` 复用 91 秒前创建的会话，280ms 后 Google 上游返回 `NOT_FOUND (code 404): Requested entity was not found.`；`0.15.2` 将其归类为不自动重试的 `UPSTREAM` 终态错误，而 AstrBot `fallback_provider_ids` 为空，因此直接输出兜底文案。下一轮重建会话（`reused=false`）立刻恢复。
- **建议**：在 AstrBot 默认配置 `agent_runner` 中将 `fallback_provider_ids` 设为 `deepseek/deepseek-flash`，遇上游偶发 404 时无缝兜底。

### 3. 历史图片超预算（`AGY [IMAGE_COUNT]`）、插件批量升级与上下文压缩配置
- **问题**：2026-12-12～12-14 私聊与好友（`471328934`）累计发图超过 8 张后永久报 `AGY [IMAGE_COUNT] 图片数量超过预算`（旧版 `0.7.4` 从最旧历史扫图直接报错，且 AstrBot `max_turns=-1` 永不截断；群内非管理员无 `/reset` 权限）。
- **处理与升级状态**：
  - 先对 `0.7.4` `media.py` 完成备份（`/home/ubuntu/astrbot/data/backups/agy_provider_media.py.20261214_133015.bak`）与补丁；随后用户全量更新插件，**`astrbot_plugin_antigravity_acp` 升级至 `0.15.2`**，上游（PR #95 / `0.14.0+`）已原生引入 `keep_recent_image_turns`（默认保留最近 2 轮历史图片），旧图爆预算问题原生根治，不再需要本地补丁。
  - **上下文压缩调优建议**（对照官方文档 + `agy_setup_6c7c6013dbe6` `max_context_tokens=None` + `history_bytes=160000`）：压缩模型改 `deepseek/deepseek-flash`、`max_turns=30`、`trim_turns=5`、`keep_recent_ratio=0.25`、`fallback_max_tokens=40000`（QQ 默认配置与微信 `Lumi` 配置需分别设置）。
  - **注意**：同期 `astrbot_plugin_bilibili_ai_bot` 从 `1.7.3` 升级至 `2.3.3`（目录重构，原有本地只读工具补丁已被新版覆盖，待后续核查工具权限与 `yt-dlp` 路径）。

### 4. 近期零散排查摘要（2026-12-10 ~ 2026-12-11）
- **2026-12-10｜停用 `astrbot_plugin_self_learning`**：排查日志高频误报「规则匹配到赞美关键词 `'好'/'6'/'强'`」源于其 `EmotionLearningGate` 复用粗糙子串词表；实查线上 `enable_llm_hooks=false`（近 7 天注入次数为 `0`），对 Lumi 回复零贡献且后台空转消耗 DeepSeek 额度。用户已在 WebUI 禁用，实测写入 `inactivated_plugins`、7833 端口关闭、新消息 0 触发。
- **2026-12-11｜排查 B 站视频 `BV11ekrzJE3P` 未看成正文**：`bilibili_ai_bot` 拉到 2010 字 AI 字幕但仅取前 1000 字做校验被误判主题不符丢弃，随后日本机房无代理直连 B 站视频流 CDN 遇 `HTTP 403 / 567` 全格式下载失败；建议将 `VIDEO_VISUAL_ANALYSIS_POLICY` 改为 `when_text_insufficient`。

---

## 2026-12-05｜群聊分段机制、免 @ 读空气选型、OOPZ 调研与 Lumi 人格调优

### 1. 排查「有时回一大段不拆分、有时拆成小段」
- **现象**：同一 QQ 群内，Lumi 有时整段发出，有时拆成多条气泡。
- **根因（非 Bug，设计如此）**：`cmd_config.json` 中 `platform_settings.segmented_reply` 配置了 `enable: true`、`regex: "[^\r\n]+"`、**`words_count_threshold: 500`**，且 `forward_threshold: 1500`：
  - 总字数 `≤ 500`：按换行拆成多条小消息（间隔 `0.8~1.8s`），实测 299 字（8 换行）拆成 5 条；
  - 总字数 `> 500`：防长文刷屏，自动取消分段整条发出（实测 654 字、909 字均单条发出）；
  - 总字数 `> 1500`：自动转为 QQ 合并转发卡片（实测 1577 字触发 `[ComponentType.Node]`）。
- **处理**：当前保持 `500` 阈值，按需可在 AstrBot 后台「消息平台配置 → 分段回复」调整。

### 2. 群聊免 @ 自主判断是否回复（读空气）插件选型调研
- **现状**：AstrBot 自带 `provider_ltm_settings.active_reply` 仅支持纯概率/关键词，不会读空气。
- **官方插件市场 Top 推荐**（实查 3500+ 插件）：
  1. **`astrbot_plugin_group_chat_plus`（chat_plus，213★）**：主打 AI 读空气 + 群聊等待窗口（GWW）；Lumi 已装的 `astrbot_plugin_self_learning` 原生内置与其对接的开关（`delegate_reply_to_group_chat_plus`），与 `LivingMemory` 零冲突。注意：开启后须关闭 AstrBot 自带主动回复，且勿开插件内尚未完善的 `enable_private_chat`。
  2. **`astrbot_plugin_angel_heart`（天使之心，155★）**：离场/在场双态 + 能量值 + 轻重双 AI，面板可查看每次回/不回的理由。
- **关键架构提醒**：无论选哪款，**读空气/秘书判断模型务必指定为 `deepseek/deepseek-flash`**，绝不要用单并发（`max_concurrent=1`）的 `agy_setup_6c7c6013dbe6`，否则群聊每条消息都进队列排队且浪费订阅额度。

### 3. OOPZ 语音/频道进人监控调研
- **监控进人方案**：OOPZ 无官方机器人开放平台，社区主线基于异步 Python SDK `oopz-sdk`（`tangqingfeng7/Oopzbot-SDK`）。已梳理 4 种方案：AstrBot 内置 `oopz-sdk` WS 实时监听插件（首选）/ 定时轮询 Diff / 本机脚本+Webhook（防日本 IP 风控）/ Playwright 网页 DOM 监控（仅限本机，勿放 2C4G 服务器）；务必用小号作哨兵并加防抖冷却。
- **插件调研：`Eason4869/astrbot_plugin_ooptra`（v2.0.1）**：
  - 需配套独立后端服务 `Eason4869/Ooptra`（v4.0.0，默认端口 `3090`），不支持单独运行；
  - 亮点：原生适配 `LivingMemory` 与 `aiocqhttp`，可让 Lumi 进 Oopz 语音房实时对话（Gemini Live / MiMo）并与 QQ 群双向同步人格和长期记忆；
  - 边界：自带 `/语音状态` 主动查询，**不自带**「进人自动发 QQ 群通知」，但可基于其本地 `VOICE_API` 极简扩展轮询通知。

### 4. Lumi 人格微调复盘（基于群聊实录与内部 `<thinking>` 分析）
- **排查方式**：直接对照 `astrbot_plugin_antigravity_acp` 的 `transcript.jsonl`（含模型内部 `<thinking>`）与完整系统提示词，排除了 `self_learning` 注入干扰。
- **发现 1（显得“傲慢/嘴硬”）**：
  - 群友多次开玩笑讨要「师傅」称呼时，Lumi 把普通敬称误归类为提示词禁止的“关系性/从属性称呼”（`不默认称呼用户为主人、恋人或其他关系性昵称`），叠加`轻微反击`+`15字短句不加软化语`显得死扛嘴硬。
- **发现 2（对“自嘲式荒诞”顺着默认贬低前提）**：
  - 群友先连续表达职业焦虑（前 3 轮 Lumi 思考充分、回应温暖），随后转用自嘲梗（“未来替代我时留个营养舱”）；该轮在 `low` 档下 `thinking` 为空（0 思考秒接），触发了提示词里“顺着荒诞往前走一步”的惯性，顺口默认了“我会替代你”的前提。
- **已落实修改**：用户已在 AstrBot 后台按**“宽泛极简底层原则（不写死具体场景词）”**完成两处微调：
  1. 放宽真实社交敬称与熟人玩笑称呼的边界（仅限制主动讨好式“主人”/恋人称呼）；
  2. 增加对自嘲/玩笑自贬背后低落情绪的察觉原则（不顺着自贬前提接梗，用自然简短的肯定或安慰托住对方）。
- **后续计划**：当前 `Lumi` 人格约 2335 字且存在多处重复表达，计划继续磨合 1～2 周攒齐真实体感后，统一做一次去重精简重构（压缩至 ~1500 字），同时待跑一次 `scripts/export_snapshot.py` 将新人格与新插件同步入库。

---

## 2026-11-23｜Codex 订阅停用，切换生图、记忆与 B 站插件链路

### 1. 排查 `/生图状态` 报 `ProviderRequestError HTTP 400`
- **根因**：GPT/Codex 订阅已停用且 OpenAI Codex 后端移除 `gpt-6.1-sol`，所有仍指向 `oauth_plug_openai_codex/gpt-6.1-sol` 的调用均返回 `status=400, reason=model_not_found`。
- **确认边界**：`astrbot_plugin_antigravity_acp`（`agy_acp`）明确仅支持 PNG/JPEG 识图输入，**不支持图片生成**。

### 2. 解决方案与线上变更
- **生图链路替换**：用户安装 `astrbot_plugin_gemini_image_generation`（v4.1.1），禁用旧自研插件 `astrbot_plugin_lumi_image`，并在新插件中配置硅基流动（SiliconFlow）API Key（模型 `Qwen/Qwen-Image`），日志实测初始化成功并注册 `gemini_image_generation` 等 LLM 工具。
- **修复同源失效的 2 个插件**（备份目录 `/home/ubuntu/astrbot/data/backups/lm-bili-to-agy-20261123-191209`）：
  - `astrbot_plugin_livingmemory_config.json`：`provider_settings.llm_provider_id` → `agy_setup_6c7c6013dbe6`（向量模型保留 `siliconflow_bge_m3`）；
  - `astrbot_plugin_bilibili_ai_bot_config.json`：`LLM_PROVIDER_ID`、`SUMMARY_PROVIDER_ID`、`VIDEO_VISION_PROVIDER_ID`、`IMAGE_VISION_PROVIDER_ID` 全部迁至 `agy_setup_6c7c6013dbe6`（已核对 `core/vision.py` 传 base64 数据流，兼容 `agy_acp` 识图）。
- **待清理历史残留**：`cmd_config.json` 中 `provider_ltm_settings.image_caption_provider_id` 此前指向 `oauth_plug_openai_codex/gpt-6.1-sol`，后续如有需要可一并清理或切换。

---

## 2026-11-22｜仓库无损重构、SnowLuma 绝版冷备、2 GiB Swap 与接入 Gemini 4 Neon

### 1. 仓库迁移重构与无损快照重导
- **问题**：2026-11-06 旧快照（`Lumi-GitHub` 与 GitHub 远端 `31dbad3`）因旧脚本盲目清洗 `_conf_schema.json` 并全局短词替换 `REDACTED`，导致多个插件代码与 schema 损坏，且残留 `BILI_JCT`、`BUVID3`、`BUVID4`、`DEDE_USER_ID`、`oauth_account_id`；本地脚本硬编码服务器 IP 与外部目录。
- **解决**：
  - 搭建双 AI 明文骨架（`AGENTS.md`、`HANDOVER.md`、`plugins/`、`config-templates/`、`deploy/`、`scripts/`、`.local/`、`_archive/`）；
  - 编写精准脱敏无损导出脚本 `scripts/export_snapshot.py`（插件字节级原样拷贝，仅脱敏运行配置并做反泄漏校验）和离线校验 `scripts/verify_snapshot.py`（AST + JSON + schema + 零误伤 `REDACTED` + 零凭据/IP 泄漏 + `prepare.py` 干跑）；
  - 抽离本机 SSH/隧道配置至 `.local/server.json`，归档 261 个历史文件至 `_archive/`；
  - 保留远端线性历史并打归档标签 `legacy-snapshot-2026-11-06`，推送重构提交至私有库 `main`。

### 2. 修复 `LivingMemory` `identity_aliases` 缺换行符
- **问题**：线上 `access_control.identity_aliases` 两条映射粘在同一行，而 `core/memory_scope.py` 按 `splitlines()` 解析，导致微信 ID 无法匹配。
- **解决**：备份至 `/home/ubuntu/astrbot/data/backups/livingmemory-aliases-20261122-222233` 并原子补上换行符，验证解析条目数 `1 → 2`。

### 3. SnowLuma 绝版镜像双地冷备与防误删保护
- **背景**：上游 `motricseven7/snowluma` 仓库已 Private，实测 Docker Hub 镜像摘要 `sha256:9b035551e861...` 已无法拉取。
- **解决**（全程零重启 `snowluma-trial` 与 QQ）：
  - 宿主机锁定本地标签 `lumi-local/snowluma:2.4.0`；
  - 离线导出只读归档 `/home/ubuntu/backups/snowluma-archive/snowluma-2.4.0-9b035551e861.tar.gz`（697.8 MiB，`chmod 444`）与 `SHA256SUMS`；
  - 编写支持断点续传的 `scripts/backup_snowluma_image.py` 拉取第二份离线副本至本机 `.local/backups/snowluma/` 并双端 SHA256 校验通过；
  - `deploy/compose.yml` 改为 `image: lumi-local/snowluma:2.4.0` + `pull_policy: never`，并在 `AGENTS.md` 写入最高级防误删红线。

### 4. 排查 2C4G 内核 OOM 并在线开启 2 GiB Swap
- **现象**：`21:37`、`21:46` 容器事件循环分别卡死 `31.6s`、`70.3s`。
- **根因**：`dmesg` 显示宿主机 `AGPatcher-Linux` 单进程占用 `1.51 GiB` 内存，而主机仅 3.8 GiB RAM 且 `Swap: 0B`，触发内核 OOM-Killer 两次击杀该进程（幸未误杀 QQ/AstrBot）。
- **解决**：在线创建 2 GiB `/swapfile`（`chmod 600`），写入 `/etc/fstab`，设置 `vm.swappiness=10` 并持久化至 `/etc/sysctl.d/99-lumi-swap.conf`。

### 5. 接入 `Gemini 4 Neon`（`astrbot_plugin_antigravity_acp`）与延迟/能力调优
- **部署**：将宿主机自包含二进制 `agy 1.5.14` 原子安装至持久目录 `/home/ubuntu/astrbot/data/bin/agy`（容器内 `/AstrBot/data/bin/agy`，与 Debian 13 GLIBC 2.41 原生兼容），设置 `max_concurrent=1`、`max_sessions=3`，通过 AstrBot WebUI 官方登录启用 `gemini-4-neon`（`agy_setup_6c7c6013dbe6`）。
- **延迟排查**：QQ 回复耗时 12～18s 源于 `default` 思考档位实为 `high`（15 字回复先思考 1085～1644 字），且 `self_learning` 每条消息同步请求失效 Codex 报错阻塞 ~0.7s；将 `thought_level` 改为 `low`（ACP 日志确认切至 `Gemini 4 Neon (Low)`，思考降至 ~273 字）且 `self_learning` 换绑后延迟显著下降。
- **开启工具与识图（重要踩坑记录）**：
  - 需双开关同时启用：插件侧 `enable_tools=True`、`enable_images=True`、`media_roots=['/AstrBot/data/temp', '/AstrBot/data/attachments', '/AstrBot/data/generated']`（缺 `media_roots` 会拒读本地图片），以及 `cmd_config.json` 中模型 `modalities=['text', 'image', 'tool_use']`；
  - **踩坑经验**：AstrBot 容器在 `docker restart` 退出阶段会把内存中的旧 `cmd_config.json` 回写覆盖磁盘。修改 `cmd_config.json` 必须先 `docker stop astrbot` → 原子写入 → `docker start astrbot`（实测 `12s` 恢复 `HTTP 200`，SnowLuma OneBot WS 自动重连，QQ 零掉线）。
