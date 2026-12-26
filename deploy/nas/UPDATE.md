# 群晖投资系统一键更新

适用于已登记的 linux/amd64 实例，项目名 investment，应用 investment-app，代理 investment-proxy。首次资料迁移、认证初始化和独立完整备份仍按 NAS 部署说明操作。首次在群晖实机使用前，先用独立的合成实例演练。不要把本机演练模板或 .env.example 覆盖到生产实例。

## 一次性准备

1. GitHub 需已有与本仓库关联、允许该工作流写入的私有包 ghcr.io/kingfxx/a-stock-analysis。包公开、缺失或无法验证时发布会失败。确认 main 的 NAS image 已成功更新 nas-stable，记下摘要。手动构建或 vX.Y.Z 发布不会更新这个通道。
2. DSM 任务账号需能访问本地 Docker、部署目录、只读配置卷在宿主的源目录和升级备份。建议限制该账号、脚本、任务和目录的写权限。能管理 Docker 的账号权限很高。确保任务环境的 PATH 能找到 python3（3.9 以上）、docker 及 Compose v2，并支持 config --format json、config --hash、--pull never 和 --no-deps。数据卷需支持硬链接，NAS 需能访问 GHCR 和受信任的 NAS_ORIGIN HTTPS 地址。不要关闭证书验证。
3. 用同一任务账号、相同 HOME 和 Docker 配置目录在终端执行 docker login ghcr.io -u 读取账号，按提示输入仅获目标包读取权的经典 PAT（read:packages）。优先使用系统凭据助手，禁止写入任务参数、项目 .env、日志或业务容器。轮换时验证新凭据后再撤销旧凭据。
4. 从可信提交生成安装包，或下载对应 Actions 的 nas-updater 制品，解开外层制品后核对内层 nas-updater.zip 与构建日志的 SHA256。解压到部署目录，例如 /volume1/docker/investment，保留 update.sh 和 tools 的相对位置。更新器不从互联网自行安装脚本。
5. 保留原 .env、实例目录、证书、Nginx 配置和卷。比对 compose.synology.yaml 与现有 compose.yaml，仅将 investment 服务的 image 改为下行，保留 pull_policy: never 和代理本地镜像。脚本读取同目录下的 compose.yaml 和 .env。若实际标签与默认值不同，先在 .env 单独一行设置 NAS_IMAGE=当前运行镜像引用，不能带引号或重复定义。

```yaml
image: ${NAS_IMAGE:-investment-local:nas-collection-verify}
```

## 首次接入与日常运行

在群晖本机执行。check 会拉取镜像并核对状态，不会冻结或重建。旧协议 1 不能查询 activity，先在页面核实无任务，确认旧镜像来源、版本、挂载和维护能力，再手动运行 bootstrap。首次接入仅允许同结构升级，若已跨库版本需先准备同结构的过渡版。旧版首次切换异常需人工核对。不要同时运行外部导入、备份、恢复或直接写库脚本。

```sh
cd /volume1/docker/investment
/bin/sh update.sh check
# 只有协议 1 首次接入才运行下一行
/bin/sh update.sh bootstrap
```

DSM 控制面板 → 任务计划程序 → 用户定义的脚本。创建“更新投资系统”，初期仅手动运行，保留执行结果和异常通知。任务内容如下。

```sh
/bin/sh /volume1/docker/investment/update.sh update
```

无需手动停止或重启容器。下载与预检期间旧应用继续工作。无更新时只核对当前服务。任务忙碌则暂缓，最终以 freeze 成功为准。脚本只重建应用，保留 investment-local:nas-previous 和原卷。切换时短暂不可用。首次验收请核对登录、个股、持仓、笔记、采集计划、应用镜像及代理。实机验证后如需自动检查，可将独立定时任务的参数改成 scheduled，仅处理普通升级，遇迁移提示手动运行。

## 备份和故障恢复

- 普通升级不生成升级快照。新增迁移（包括纯数据修正）在首次迁移写入前调用 SQLite Backup API 一次。副本在实例数据卷 backups/pre-migration-*.sqlite3，登记为 upgrade-运行号.json。宿主核对 SHA256 后才放行。日常自动备份独立计算，可能因到期产生其他副本。
- 不复制 Source、PDF、笔记附件、凭据或其他业务目录。涉及外部文件迁移要单独处理。所有存量批量变更必须登记为新增的编号迁移，禁止修改已发布脚本。启动或迁移相关代码变更按 CI 提示更新 upgrade-review.txt，声明不兼容或外部变更还须同步修改 nas_upgrade.release_info。
- 执行 /bin/sh update.sh status 查看 .nas-update/latest.json，按运行号查看同目录历史记录。保留该目录、旧镜像及对应升级副本，不要直接删除 .nas-release-hold、清理卷或强制重建。冻结结果不明时先核对实际容器、任务和标记归属。
- 已确认放行意图但命令中断时，使用 /bin/sh update.sh finish 复核镜像、解除本次维护并检查就绪。若仅 HTTPS 检查失败，先排查 DNS、端口、证书和代理。不要恢复旧库。
- 放行前普通候选失败时会尝试旧镜像配原库。中断后检查状态，再手动执行 /bin/sh update.sh recover。该命令可能继续放行已验证的迁移候选，或切回兼容旧镜像。备份失败只有在明确记录尚未写库且旧库校验通过时才允许自动切回。首次接入、配置变化、无法确认归属或库状态的情况保留现场。
- 迁移已写入而候选失败时，先停止有问题的候选并隔离故障库及其 WAL、SHM。核对运行号、实例、旧版和副本 SHA256，用旧版在独立路径验证副本完整性与业务数据。确认没有放行后的新增写入，再由管理员安排恢复和旧版重建。不要将旧 WAL 或 SHM 与副本混用。升级备份不能恢复库外变更。
