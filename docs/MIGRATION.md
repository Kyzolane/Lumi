# 带着 Lumi 的记忆换机

现有部署从仓库根目录运行 `sudo python3 deploy/lumi.py doctor`。该命令只读，检查容器、挂载、配对、记忆库路径和文件可移植性。它会扫描两个数据目录，在低峰使用。无需为试用而停止服务。

| 目标 | 使用入口 | 产物 |
|---|---|---|
| 全新安装 | README 中的 prepare.py | 空白实例，需补凭据及插件 |
| 同步公开代码 | scripts/export_snapshot.py | 脱敏模板、源码及依赖清单，发布前仍要核查隐私 |
| 私人换机 | deploy/lumi.py | 加密的容器快照和两个完整数据目录，包含私人内容 |

**从空模板搭建时**，在 deploy 目录执行 `python3 prepare.py`，配对令牌自动写入 `runtime/lumi.env`。准备授权文件和模型配置后，使用 `docker compose --env-file runtime/lumi.env up --build -d`。已恢复的实例请使用本文的 start 命令，它会同时加载运行目录内的镜像覆盖文件。公开模板与真实实例可能有版本差异，切勿用模板恢复历史记忆。

## 迁移范围

- 支持单机 Linux、同 CPU 架构、Python 3.12+、GnuPG 2.2+、本机 Docker Engine 与 Compose v2。两端使用相同版本的本仓库。以可信管理员在自有主机执行，勿设置远程 Docker context。确认目标机没有其他同名 Compose 项目、端口冲突或运行中的旧实例。
- 读取两个容器的实际挂载来源，要求各有一个目录，分别映射到 `/AstrBot/data`、`/app/llbot/data`。完整带走插件及其本地补丁、模型配置、人格库、LivingMemory、索引、AGY 数据和 LLBot 会话等。若有额外挂载、特殊文件或越界软链接，会拒绝操作。单独的外置知识库、远程服务、宿主机任务、其他容器和旧 SnowLuma 冷备不在范围内。
- Docker commit 保存容器文件层和配置，挂载卷另行归档。[Docker commit](https://docs.docker.com/reference/cli/docker/container/commit/) · [save](https://docs.docker.com/reference/cli/docker/image/save/) · [load](https://docs.docker.com/reference/cli/docker/image/load/)。目标网络、端口、资源限制与 LLBot 启动参数采用本仓库 Compose。特殊宿主机设置需要另行核对。更换 IP 后平台可能要求重新登录或授权。
- **私有镜像可能带有环境变量和授权信息。** 备份仅限自己使用。不要向镜像仓库推送，不要在 Git、聊天或公共云盘分享。选择足够长的独立随机口令，单独保管，丢失无法恢复。仅恢复自己可信的归档。临时明文镜像和恢复数据要求受保护的本地磁盘。程序正常退出会清理暂存目录和本次新建的随机镜像标签，中断后需检查残留。勿全局清理 Docker。
- 预留数据、镜像临时副本和至少 15 GiB 安全余量。检查 `df -h` 和 `docker system df`，尤其注意 Docker 存储与备份目录分区不同的情况。基于镜像大小的空间估算不能涵盖所有可写层。归档不压缩以降低 CPU 负载。大文件会延长停机时间。

## 1. 在旧机检查

```sh
sudo python3 deploy/lumi.py doctor
```

容器名称默认是 astrbot 和 llbot。若不同，给 doctor 和 backup 都加上 `--astrbot 实际名称 --llbot 实际名称`。从本工具恢复的实例可用 `docker compose -p lumi-portable --env-file deploy/runtime/lumi.env -f deploy/compose.yml ps` 查看名称。检查插件数、AGY 可执行状态和记忆库数。未通过检查时先排查，原始数据不动。

## 2. 在约定的维护窗口制作备份

确认目标机已就绪，记录原启动命令，暂停其他可能写入数据卷的任务。**自行确认后**先停止 QQ 接入，再正常停止 AstrBot，保留容器。不要执行 down。工具不代为停机，运行中会拒绝打包。使用仓库外的私有目录，以下示例在当前登录用户的主目录创建归档。

```sh
sudo python3 deploy/lumi.py backup "$HOME/lumi-move.lumi.gpg"
sudo python3 deploy/lumi.py verify "$HOME/lumi-move.lumi.gpg"
```

backup 不覆盖同名文件。verify 只在隔离目录解包，检查 GPG 完整性、文件 SHA-256、架构、SQLite 及配对信息，不加载镜像、不启动容器。文件通常由 root 持有，使用有读取权限的安全传输方式移到新机，限制权限为 0600。旧机和新机不要同时使用同一套真实登录态。

## 3. 在目标机恢复

从相同提交取得代码。保留空的部署位置，不要先运行 prepare.py。恢复使用 `deploy/runtime/`，拒绝覆盖或合并现有目录。恢复成功前不会启动服务。只有下列最后一条命令会启动新实例。

```sh
sudo python3 deploy/lumi.py restore "$HOME/lumi-move.lumi.gpg"
sudo python3 deploy/lumi.py start
```

restore 在隔离目录完成验证后加载镜像、核对镜像 ID、写入权限受限的环境文件，再发布运行目录。Docker 加载失败可能留下本次私有镜像，检查后仅处理本次标签。start 只使用本次恢复的镜像，不拉取 latest 或重新构建。迁移模式不要单独运行裸的 docker compose up，也不要运行 restore_personas.py，否则可能用旧人设覆盖当前数据。

## 4. 验收与回滚

1. 核对新机容器、日志和内存余量，确认 OneBot 连接、QQ/微信登录、模型授权及私聊回复。必要时手动重登。不要贴出令牌、原始配置或完整日志。
2. 对比源端插件清单和禁用状态，核对 B 站解析、语音、群路由和定时任务。验证一项已知私聊记忆能在私聊召回，在群聊不可见。验证测试记忆写入、重启后读取和删除。核对索引及 embedding 维度。
3. 若新机验收失败，先停新机，再按原方式启动旧机。切换后若已收到新消息，先保存差异再回滚，以免丢掉新记录。保留旧机和独立加密备份直到验收完成。

## 测试边界

```sh
python3 deploy/test_lumi.py -v
python3 scripts/verify_snapshot.py
```

第一组使用真实 GnuPG、SQLite 和合成数据，模拟 Docker。第二组检查代码、配置与全新部署准备。另有可选 Docker 实测脚本，需要本机已有可信的 busybox:1.36 镜像、足够的磁盘和 Docker 权限。在隔离测试机运行 `sudo bash deploy/test_docker_migration.sh`，脚本仅创建随机命名、禁用网络的临时测试容器，验证容器层、镜像存取及 Compose 解析。它不会登录 QQ，无法替代真实双机验收。
