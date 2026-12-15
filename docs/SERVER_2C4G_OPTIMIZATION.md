# 2C4G 日本云服务器稳定性与余量优化方案

> 创建日期：2026-12-15  
> 适用范围：Lumi 线上宿主机（2 vCPU / 3.8 GiB RAM + 2.0 GiB Swap / 77 GiB 磁盘，日本机房）  
> 核心目标：**所有运行项目都留有充足余地，不易 OOM、不易撑爆磁盘、不易跨区超时、单点出故障不拖垮整机。**

---

## 1. 实测现状基线（2026-12-15 迁至 LuckyLilliaBot 后）

| 指标 | 当前实测 | 健康目标底线 | 当前评价 |
| --- | --- | --- | --- |
| CPU / Load (1m/5m/15m) | 2 vCPU，`0.01 / 0.04 / 0.02` | 常态 15m 负载 `< 1.2` | 非常充裕 |
| 物理内存 | `1.1 GiB` 已用 / **`2.7 GiB` 可用**（71% 余量） | 常态可用 `≥ 1.2 GiB`（≥30%） | 充裕（较 SnowLuma 多出 ~850 MiB） |
| Swap | `98 MiB` 已用 / `2.0 GiB` 总量（`swappiness=10`） | 保持 2 GiB 缓冲，常态已用 `< 512 MiB` | 健康 |
| 根分区磁盘 | `27 GiB` 已用 / **`50 GiB` 可用**（36% 已用） | 可用 `≥ 15 GiB`（≥20%） | 充裕，但存在日志/旧镜像增长隐患 |
| `astrbot`（v4.30.4） | `427.6 MiB` RAM / `23 PIDs` / 无硬上限 | 限额内留 4× 以上余量 | **缺少容器限额与日志轮转** |
| `llbot`（9.0.13 direct） | `161.6 MiB` RAM / `31 PIDs` / 无硬上限 | 限额内留 4× 以上余量 | **缺少容器限额与日志轮转** |
| `piik-piik-1` | `13.95 MiB` RAM / `8 PIDs` / 无硬上限 | 限额内留余量 | **缺少容器限额与日志轮转** |

---

## 2. 本次体检发现的 5 个真实隐患

1. **所有容器均无内存 / CPU / PID 护栏（`MemLimit=0`, `NanoCPUs=0`）**  
   一旦单个插件（批量生图、视频抽帧、异常循环）发生内存尖峰，会直接吃穿整机 4 GiB 内存，导致 Linux OOM Killer 误杀 `llbot` 或 `sshd`。
2. **日志无封顶，存在慢性撑爆磁盘风险**  
   - 宿主机 `/var/log/journal` 已累积 **`1.9 GiB`**；
   - Docker 未配置 `daemon.json` 且各容器 `LogOpts={}`，长跑后 `*-json.log` 无限增长。
3. **日本机房混用国内镜像源，装包/更新易超时**  
   - AstrBot `cmd_config.json` 的 `pypi_index_url` 默认仍为 `https://mirrors.aliyun.com/pypi/simple/`，实测下载 63.7 MB `opencv-python-headless` 触发 600 秒超时；切回官方 `https://pypi.org/simple/` 速度 `6.5 MB/s`（16 秒完成）。
4. **应用层并发与缓存未按 2C4G 瘦身**  
   - `astrbot/data/temp` 残留 **`183 MiB`** 历史媒体；
   - `gemini_image_generation` 默认并发 `3`、缓存上限 `512 MiB`；
   - `agent_runner.fallback_provider_ids` 为空（上游偶发 404 时直接报错）。
5. **历史旧镜像与旧迁移目录占约 `10 GiB` 磁盘（须防误删绝版镜像）**  
   - `docker system df` 显示约 `9.25 GiB` 可回收旧镜像，另有 `/home/ubuntu/lumi-update-20261104`（`757 MiB`）。
   - **最高红线**：严禁运行 `docker image prune -a` / `docker system prune -a`（会误删绝版 `lumi-local/snowluma:2.4.0` 与 `lumi-local/astrbot:v4.29.4-backup`）。

---

## 3. 分阶段优化实施方案（低风险递进，随时可回滚）

### 阶段一：宿主机零中断瘦身与内核微调（0 停机，随时可执行）
1. **收口 systemd journal 日志上限**（立省 `~1.7 GiB`）：
   - 写入 `/etc/systemd/journald.conf.d/99-lumi-limit.conf`：`SystemMaxUse=200M`、`MaxRetentionSec=14day`，重启 `systemd-journald` 并执行 `journalctl --vacuum-size=200M`。
2. **微调内核页缓存回收倾向**：
   - 在 `/etc/sysctl.d/99-lumi-swap.conf` 保留 `vm.swappiness=10`，补充 `vm.vfs_cache_pressure=50`（减少小内存机器频繁淘汰 inode/dentry 缓存造成的抖动），执行 `sysctl --system` 即时生效。
3. **清理 `astrbot/data/temp` 超 14 天陈旧临时媒体**：
   - 仅清理 `mtime > 14 天` 的临时音视频/图片缓存，保留近期文件，不影响任何对话记录或插件数据。

### 阶段二：容器资源护栏与日志轮转（单容器短重启 ~10 秒，需用户确认后执行）
为 3 个主力容器的 `compose.yml` 补齐 **充裕但有封顶** 的资源配额 + `json-file` 日志轮转（单容器日志封顶 `30 MiB`）：

| 容器 | 常态实测内存 | 建议 `mem_limit` | 建议 `memswap_limit` | 建议 `cpus` | 建议 `pids_limit` | 日志策略 |
| --- | --- | --- | --- | --- | --- | --- |
| `astrbot` | ~428 MiB | **`2048m`**（4.8× 余量） | `3072m` | `1.5` | `256` | `10m × 3` |
| `llbot` | ~162 MiB | **`768m`**（4.7× 余量） | `1024m` | `0.75` | `128` | `10m × 3` |
| `piik-piik-1` | ~14 MiB | **`256m`**（18× 余量） | `384m` | `0.5` | `64` | `10m × 3` |
| **宿主机保留** | — | **`~1.0 GiB+`** | `~1.0 GiB` | `≥0.5` 缓冲 | — | journal `200M` |

> **为什么配额总和略高于 3.8 GiB 却留出宿主机余地？**  
> 三个容器常态合计仅占 `~603 MiB`，给 `astrbot` 2 GiB 是为应对视频/生图突发；任一容器失控都会被自身 cgroup 截停并自动拉起，绝不会波及另两个容器或 SSH。

### 阶段三：AstrBot 与插件层 2C4G 友好配置（WebUI 改完即生效，无需改代码）
1. **PyPI 镜像源切海外官方**：AstrBot WebUI → 设置 → `PyPI 镜像源` 改为 `https://pypi.org/simple/`，彻底解决日本机房更新插件超时。
2. **上下文压缩与兜底模型**：
   - 压缩模型统一用 `deepseek/deepseek-flash`，`max_turns=30`、`trim_turns=5`、`keep_recent_ratio=0.25`、`fallback_max_tokens=40000`（QQ 与微信两套配置分别设）；
   - `agent_runner.fallback_provider_ids` 设为 `["deepseek/deepseek-flash"]`，防止 AGY 偶发 404 直接吐报错。
3. **重资源插件克制并发**：
   - `astrbot_plugin_gemini_image_generation`：`generation_max_concurrency` 改 `2`、`batch_concurrency` 改 `2`、`image_cache_max_size_mb` 改 `256`；
   - `astrbot_plugin_bilibili_ai_bot`：`VIDEO_VISUAL_ANALYSIS_POLICY` 设为 `when_text_insufficient`（优先字幕，减少 2C 机器抽帧与下载压力）。
4. **确认禁用非必要插件**：`astrbot_plugin_lumi_gap_recovery`、`astrbot_plugin_self_learning`、`astrbot_plugin_lumi_image` 保持禁用状态。

### 阶段四：定向磁盘清理与低频只读体检（按需确认后执行）
1. **按精确 ID 清理废弃容器/旧镜像**：
   - 仅在逐条核对 ID 后，按需清理已退出的 `snowluma-trial-before-20261104`（旧版 `29536cd34e9c`）及 `/home/ubuntu/lumi-update-20261104`（`757 MiB`）；
   - **绝对保留**：`lumi-local/snowluma:2.4.0`（`9b035551e861`）、`lumi-local/astrbot:v4.29.4-backup`（`72f341f0ffcf`）、`/home/ubuntu/backups/snowluma-archive/` 及 `lumi-snowluma-*` 卷。
2. **轻量体检脚本（只读）**：
   - 随时可用本仓库只读巡检命令检查：内存余量 `< 1.0 GiB`、Swap 已用 `> 1.0 GiB`、磁盘已用 `> 75%`、容器重启次数增长，做到提前发现而非事后救火。

---

## 4. 实机落地验收记录（2026-12-15 已执行全部 4 阶段）

| 项目 | 优化前 | 优化后（实测） | 状态 |
| --- | --- | --- | --- |
| 根分区磁盘占用 | `27 GiB / 77 GiB`（已用 36%，剩 50G） | **`19 GiB / 77 GiB`（已用 24%，剩 59G）** | 已释放 ~8 GiB |
| 物理内存可用 / Swap 已用 | `2.7 GiB` 可用 / `98 MiB` Swap | **`2.8 GiB` 可用 / `83 MiB` Swap** | 余量 73%+ |
| `/var/log/journal` | `1.9 GiB`（无上限） | **`179 MiB`**（`SystemMaxUse=200M`, 14 天） | 已封顶 |
| `astrbot/data/temp` | `183 MiB` | **`41 MiB`**（清理 182 个超 14 天旧文件） | 已瘦身 |
| `sysctl` 内存策略 | `swappiness=10`, `vfs_cache_pressure=100` | `swappiness=10`, **`vfs_cache_pressure=50`** | 已持久化 |
| 容器护栏与日志轮转 | 3 容器全 `MemLimit=0`、无日志上限 | `astrbot(2G/1.5C)`、`llbot(768M/0.75C)`、`piik(256M/0.5C)` + 全员 `10m×3` | 全部生效 |
| AstrBot / 插件 2C4G 参数 | 微信配置仍旧默认、`fallback=[]`、生图并发 3/缓存 512M | 双端对齐官方 PyPI + 压缩 + `fallback=["deepseek/deepseek-flash"]`；生图并发 2/缓存 256M | 全部生效 |
| 废弃 SnowLuma 与旧迁移清理 | 2 个退出容器 + 3 个卷 + 2 个 Nov04 旧镜像 + `757M` 旧目录 | 全部移除（按红线保留 `lumi-local/snowluma:2.4.0` 与 `698M` 只读离线冷备） | 0 残留容器 |
| 业务验收 | — | `astrbot`（`348M/2G`）、`llbot`（`118M/768M`，自动快登免扫码）、`piik`（`25M/256M`）、生图/记忆/QQ/微信全绿 | 全部通过 |

---

## 5. 未来新增项目准入原则（2C4G 不翻车守则）

在向这台 2C4G 日本服务器部署**任何新项目/新插件**前，必须先过 4 关（已固化到 `.agents/skills/server-2c4g-guard/SKILL.md`）：
1. **内存账先算清**：新服务峰值内存 + 当前已用内存须保证宿主机仍留有 `≥ 1.2 GiB` 可用余量；
2. **拒绝重型常驻**：不新上带桌面 GUI / Chromium / 本地推理模型的容器；
3. **带护栏上线**：首次启动就配好 `mem_limit`、`cpus`、`pids_limit`、`logging` 与 `healthcheck`，管理端口仅绑 `127.0.0.1`；
4. **先备份再动线上**：改动前留时间戳备份与 10 秒回滚路径。
