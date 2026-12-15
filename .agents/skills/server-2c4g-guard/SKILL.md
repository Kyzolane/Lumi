---
name: server-2c4g-guard
description: >-
  2C4G 日本云服务器容量评估、稳定性优化与防错护栏工作流。每当要在 Lumi 线上服务器部署新服务、安装或升级插件/镜像、调整并发与缓存、清理磁盘或执行服务器体检优化时必须触发使用，确保所有项目留有充足余地且不触碰 SnowLuma 绝版镜像与线上登录态红线。
---

# 2C4G 日本云服务器防错与余量优化技能（`server-2c4g-guard`）

## 何时使用

- 准备在线上 2C4G 日本服务器上**新增容器/服务**、**安装或升级 AstrBot 插件/镜像**；
- 执行**服务器性能优化、内存/磁盘/日志治理、故障预防或健康体检**；
- 调整 LLM 并发、生图并发、上下文压缩、PyPI 镜像源或网络路由参数。

详细基线与阶段方案始终以仓库内的 `docs/SERVER_2C4G_OPTIMIZATION.md` 为准。

## 核心红线（绝不可违背）

1. **留足余量底线**：
   - 物理内存常态可用 `≥ 1.2 GiB`（约 30%+），保持 `2 GiB Swap`（`vm.swappiness=10`）；
   - 磁盘可用空间 `≥ 15 GiB`（约 20%+）；
   - 常态 15 分钟 CPU 负载 `< 1.2`。
2. **禁止擅自重启与断登录态**：未经用户明确批准，不得重启 `astrbot`、`llbot` 或 `snowluma-trial`，不得破坏 QQ / 微信 / B站登录态。
3. **SnowLuma 绝版镜像最高保护**：
   - **严禁**执行 `docker image prune -a`、`docker system prune -a`、`docker rmi` 删除 `lumi-local/snowluma:2.4.0`（`9b035551e861`）或 `lumi-local/astrbot:v4.29.4-backup`；
   - **严禁**删除 `/home/ubuntu/backups/snowluma-archive/`、`lumi-snowluma-*` 卷及本机 `.local/backups/snowluma/`。
4. **日本节点路由正确**：
   - PyPI 用官方 `https://pypi.org/simple/`，避免走国内镜像超时；
   - LuckyLilliaBot 签名线路保持 `NTQQ_SIGN_CDN=cf`；
   - 所有管理 WebUI 端口仅绑定宿主机 `127.0.0.1` 并通过 SSH 隧道访问。
5. **零凭据回显与零泄漏**：禁止在日志、脚本输出、文档、提交或对话中打印任何真实 Key / Token / Cookie / 密码 / 服务器 IP。

## 标准 5 步执行流程

### 1. 只读基线体检（先测再改）
通过 `scripts/remote_exec.py` 采集当前真实余量（不靠猜）：
- `free -h`、`uptime`、`df -h /`、`sysctl vm.swappiness vm.vfs_cache_pressure`；
- `sudo -n docker stats --no-stream` 与各容器 `MemLimit` / `NanoCPUs` / `LogConfig`；
- `/var/log/journal` 与 `/var/lib/docker/containers/*/*-json.log` 体积、`sudo -n docker system df`。

### 2. 容量与风险评估
在提出或执行变更前，核对 4 项：
- 新增或改动后，峰值内存是否会压缩宿主机可用内存至 `< 1.2 GiB`；
- 是否引入高内存/高 CPU 进程（如 Chromium、桌面 GUI、本地向量/大模型推理、高并发抽帧/生图）；
- 是否已配置单容器日志轮转（`max-size: "10m"`, `max-file: "3"`）；
- 是否有明确回滚路径（时间戳备份或旧镜像本地标签）。

### 3. 容器标准护栏模板（新建/改造 Docker Compose 必带）
参考单机 2C4G 分配预算：
- `astrbot`：`mem_limit: 2048m`、`memswap_limit: 3072m`、`cpus: 1.5`、`pids_limit: 256`
- `llbot`：`mem_limit: 768m`、`memswap_limit: 1024m`、`cpus: 0.75`、`pids_limit: 128`
- 辅助轻量服务（如 `piik`）：`mem_limit: 256m`、`memswap_limit: 384m`、`cpus: 0.5`、`pids_limit: 64`
- 统一日志配置：
  ```yaml
  logging:
    driver: json-file
    options:
      max-size: "10m"
      max-file: "3"
  ```

### 4. 分阶段安全实施（先备份、原子写、经确认再重启）
- **无停机项优先**：`journald` 上限（`200M`）、`sysctl`（`vm.vfs_cache_pressure=50`）、超期临时文件清理、WebUI 并发/镜像源参数调整；
- **需重建容器项**：先向用户列明影响时长（通常 `< 15 秒`）与回滚命令，获明确确认后再逐个 `docker compose up -d`；
- **磁盘清理**：必须先列出精确文件/镜像 ID 并确认不在保护白名单内，严禁通配或全量 prune。

### 5. 变更后验收与文档同步
- 复测 `free -h`、`docker stats --no-stream`、目标服务 HTTP/WS 联通状态；
- 将生效变更同步记录到 `docs/SERVER_2C4G_OPTIMIZATION.md`、`docs/OPS_LOG.md` 与 `HANDOVER.md`；
- 提交前运行 `python scripts/verify_snapshot.py` 确认 `ALL_CHECKS_PASSED`。
