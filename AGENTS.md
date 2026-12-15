# AGENTS.md — Lumi 养成计划双 AI 协作规范

本仓库由 **Antigravity** 与 **GPT / Codex** 共用同一个本地 Git 工作目录与**公开** GitHub 仓库，所有源码与配置模板均以**明文**追踪，便于双 AI 通过 `git diff` / `git log` 互审；每次提交必须确保零密钥、零 IP、零本机路径泄漏。

## 1. 目录职责与边界

| 路径 | 是否入 Git | 说明 |
| --- | --- | --- |
| `AGENTS.md` / `HANDOVER.md` / `README.md` / `docs/` | 是 | 协作规范、线上架构交接、2C4G 优化蓝图与历史排障/变更日志 |
| `.agents/skills/` | 是 | 项目级 Agent Skill（如 `server-2c4g-guard`，双 AI 共享自动发现） |
| `plugins/` | 是 | 线上 9 个 AstrBot 插件的**无损明文源码**（含本地定制补丁与各自 LICENSE） |
| `config-templates/` | 是 | 经精准脱敏的 AstrBot / SnowLuma 配置模板与 `personas.json`（不含密钥与聊天库） |
| `deploy/` | 是 | `compose.yml`、`Dockerfile.astrbot`、`requirements-runtime.txt`、`prepare.py`、`restore_personas.py`、`snapshot-manifest.json`、`redaction-report.json` |
| `scripts/` | 是 | 零硬编码的本机运维、SSH 隧道、无损导出与自动校验脚本 |
| `.local/` | **严禁** | 本机专属配置（`.local/server.json` 含服务器 IP、SSH 私钥路径等） |
| `_archive/` | **严禁** | 历史一次性排查脚本、旧日志、旧 zip 与 2026-11-06 旧快照备份 |
| `deploy/runtime/` | **严禁** | 恢复部署时生成的运行期数据卷、数据库与临时凭据 |

## 2. 双 AI 协作工作流

1. **开工前先看上下文**：
   - 先读 `HANDOVER.md` 与 `docs/OPS_LOG.md`（最近记录），再执行 `git status` 和 `git log -n 5 --oneline`，确认线上最新状态与另一位 AI 最近是否已提交改动。
2. **提交前必须过校验**：
   - 任何涉及 `plugins/`、`config-templates/`、`deploy/`、`scripts/` 的修改，提交前必须运行：
     ```powershell
     python scripts/verify_snapshot.py
     ```
   - 必须保证输出 `ALL_CHECKS_PASSED`（Python AST、JSON 合法性、`_conf_schema.json` 完整、无误伤 `REDACTED`、无密钥/IP/本机路径泄漏、`deploy/prepare.py` 干跑通过）。
3. **禁止回退到盲目脱敏**：
   - **严禁**对 `plugins/` 下的 `_conf_schema.json` 或源码做键名清洗或全局短词替换。
   - 脱敏仅允许针对 `config-templates/` 的明确运行配置文件凭据字段执行，且需同步通过泄漏检测。
4. **第三方插件补丁必须登记**：
   - 如对第三方插件打本地补丁，必须同步更新 `HANDOVER.md` 的「第三方插件本地定制补丁清单」，防止未来插件升级时覆盖修复。
5. **保持提交颗粒度清晰**：
   - 提交说明使用简洁中文或中英清晰摘要，说明改动范围与验证方式；避免将无关临时文件带入 commit。

## 3. 线上服务器安全红线

- **只读优先**：使用 `scripts/remote_exec.py` 执行远程命令（自动读取 `.local/server.json`，禁止在仓库代码中硬编码 IP 或路径）。
- **严禁擅自重启容器或 QQ**：未经用户明确确认，不得重启 `astrbot`、`llbot` 或 `snowluma-trial`，不得触碰 QQ / 微信 / B站登录态。
- **SnowLuma 绝版镜像最高保护红线（上游已 Private）**：
  - `motricseven7/snowluma@sha256:9b035551e861...`（本地标签 `lumi-local/snowluma:2.4.0`）上游仓库与 Docker Hub 均已不可公开拉取，属于**不可再生核心镜像**。
  - **严禁**在任何情况下执行 `docker image prune -a`、`docker system prune -a`、`docker rmi motricseven7/snowluma`、`docker rmi lumi-local/snowluma:2.4.0` 或 `docker pull motricseven7/snowluma`！
  - 宿主机离线归档位于 `/home/ubuntu/backups/snowluma-archive/`（只读保护），本机副本位于 `.local/backups/snowluma/`（已 `.gitignore`），严禁删除。
- **线上修改必先备份与校验**：如用户授权修改线上文件，必须先在 `/home/ubuntu/astrbot/data/backups/` 建立时间戳备份，并在写入前完成 `ast.parse` / `json.loads` 校验与原子替换。
- **严禁回显真实凭据**：任何脚本输出、日志、文档或对话回复中，禁止打印真实 API Key、OAuth Token、Cookie、密码或 SSH 私钥内容。

## 4. 2C4G 日本云服务器资源预算与防错铁律（每次对话必记）

> **核心原则**：线上宿主机为 **2 vCPU / 4 GiB RAM / 77 GiB 磁盘的日本云服务器**，运行的所有项目（`astrbot`、`llbot`、`piik` 及未来新增服务）**必须留有充足余地，严防 OOM、日志打满磁盘、跨区超时与单点雪崩**。完整方案见 `docs/SERVER_2C4G_OPTIMIZATION.md`，变更前需结合项目 Skill `.agents/skills/server-2c4g-guard/SKILL.md` 核查。

1. **硬性余量底线**：
   - 宿主机常态可用内存保持 **`≥ 1.2 GiB`（约 30%+）**，保留 `2 GiB Swap`（`vm.swappiness=10`）作为突发缓冲；
   - 根分区磁盘可用空间保持 **`≥ 15 GiB`（约 20%+）**；15 分钟 CPU 负载常态 `< 1.2`。
2. **容器隔离与日志封顶**：
   - 新增或改造任何 Docker 服务，必须设置 `mem_limit`、`cpus`、`pids_limit`（不留 `MemLimit=0` 裸奔），且所有容器必须开启日志轮转（`json-file`，`max-size: "10m"`、`max-file: "3"`）；宿主机 `systemd-journald` 上限控制在 `200M`。
   - 默认单机预算参考：`astrbot`（`2048m` / `1.5 CPU`）、`llbot`（`768m` / `0.75 CPU`）、`piik`（`256m` / `0.5 CPU`），为 OS / SSH / 缓存留足 `~1 GiB` 缓冲。
3. **日本机房网络路由优先直连海外**：
   - PyPI 优先使用官方 `https://pypi.org/simple/`（避免走阿里云/清华等国内镜像触发 600s 超时）；
   - LuckyLilliaBot 签名线路保持 `NTQQ_SIGN_CDN=cf`（直连 Cloudflare 东京节点）；
   - 严禁在 2C4G 上引入重量级桌面/无头浏览器/本地大模型进程，优先使用纯协议与云端 API。
4. **应用并发克制与故障兜底**：
   - 高耗资源任务（图片生成并发 `1~2`、视频分析 `when_text_insufficient`、`agy` 并发 `1~2`、上下文压缩模型用轻量 `deepseek/deepseek-flash`）必须限流防尖峰；
   - 关键 LLM 链路建议配置 `fallback_provider_ids`，避免偶发上游 404/限流直接吐硬错误。
5. **变更必留回滚与精准清理**：
   - 任何服务器调优分阶段执行，写盘前先备份；释放磁盘只能按具体目录或镜像 ID 核对后定向清理，**永远不跑全局 `docker image/system prune -a`**。
