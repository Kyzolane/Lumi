# Lumi 运维与问题排查记录（OPS_LOG）

> 本文件按时间顺序记录 Lumi 线上变更、故障排查根因、实机验证结论与经验教训，供后续新对话（Antigravity / Codex）在上下文压缩或跨会话接力时快速恢复完整背景。
> 严禁在此文件记录任何真实 API Key、OAuth Token、Cookie、密码或服务器 IP。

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
