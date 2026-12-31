# 群晖投资系统一键更新

适用于已登记的 linux/amd64 实例，项目名 investment，应用 investment-app，代理 investment-proxy。首次资料迁移、认证初始化和独立完整备份仍按 NAS 部署说明操作。首次在群晖实机使用前，先用独立的合成实例演练。不要把本机演练模板或 .env.example 覆盖到生产实例。

## 一次性准备

1. GitHub 需已有与本仓库关联、允许该工作流写入的公开包 ghcr.io/kingfxx/a-stock-analysis。包未公开、缺失或无法验证时发布会失败。确认 main 的 NAS image 已成功更新 nas-stable，记下摘要。手动构建或 vX.Y.Z 发布不会更新这个通道。
2. DSM 任务账号需能访问本地 Docker、部署目录、只读配置卷在宿主的源目录和升级备份。建议限制该账号、脚本、任务和目录的写权限。能管理 Docker 的账号权限很高。确保任务环境的 PATH 能找到 python3（3.9 以上）、docker 及 Compose v2，并支持 config --format json、config --hash、--pull never 和 --no-deps。数据卷需支持硬链接，NAS 需能访问 GHCR 和受信任的 NAS_ORIGIN HTTPS 地址。不要关闭证书验证。
3. 群晖可匿名拉取公开镜像，无需登录 GHCR 或配置 GitHub 令牌。用 DSM 任务账号执行下方 check 验证拉取权限和连通性。
4. 从可信提交生成安装包，或下载对应 Actions 的 nas-updater 制品，解开外层制品后核对内层 nas-updater.zip 与构建日志的 SHA256。解压到部署目录，例如 /volume1/docker/investment，保留 update.sh 和 tools 的相对位置。更新器不从互联网自行安装脚本。
5. 保留原 .env、实例目录、证书、Nginx 配置和卷。比对安装包内的 compose.synology.yaml 与现有 compose.yaml，仅将 investment 服务的 image 改为下行，保留 pull_policy: never 和代理本地镜像。脚本读取同目录下的 compose.yaml 和 .env。若实际标签与默认值不同，先在 .env 单独一行设置 NAS_IMAGE=当前运行镜像引用，不能带引号或重复定义。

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

无需手动停止或重启容器。下载与预检期间旧应用继续工作。镜像下载未完成时约每 20 秒输出等待提示，完成后核对摘要和镜像身份。无更新时只核对当前服务。任务忙碌则暂缓，最终以 freeze 成功为准。脚本只重建应用，保留 investment-local:nas-previous 和原卷。切换时短暂不可用。首次验收请核对登录、个股、持仓、笔记、采集计划、应用镜像及代理。实机验证后如需自动检查，可将独立定时任务的参数改成 scheduled，仅处理普通升级，遇迁移提示手动运行。

## 安全重启

DSM 以 root 手动执行 `/bin/sh /volume1/docker/investment/update.sh restart`。需要协议 2。检查任务空闲并冻结后，通过 /usr/syno/bin/synowebapi 调用 SYNO.Docker.Container v1 stop，核对退出码后按原容器 ID 启动，验证数据库、健康状态和 HTTPS。不会拉取新镜像、重建容器或修改 .env。可创建单独的手动任务，不替换 update。

升级和回退使用同一原生停机接口。要求应用配置 300 秒停机宽限期，调用等待上限 330 秒。不会改用 docker stop。命令正常返回但 DSM 回执未确认时，只有 Docker 确认同一容器、镜像、同一次启动已正常退出，退出码为零且无重启、OOM、残留进程或错误时才继续。回执指向其他容器、命令超时或非零退出均中止。先查 status 和容器实际状态，确认后再用 recover 或 finish。保留 DSM 原有告警设置，直接执行 docker restart 仍可能产生提示。

## 备份和故障恢复

安全重启与协议 2 的普通升级在放行前使用 check 校验挂载及迁移历史。确认上次正常退出时，启动保留外键和业务关系检查。新版本首次切换、迁移、恢复重载、异常退出或无法确认时，仍执行 SQLite 完整性检查。若此时失败，按已记录放行意图处理，不自动还原。迁移、首次接入及回退保留 release-check。输出左侧为累计秒数，右侧为本阶段耗时。status 的 timings 与 elapsed_seconds 记录最近一次事务保存时的进度，续办从本次命令重新计时。业务初始化耗时包含数据库检查和恢复，不能视为单独的 SQL 耗时。

- 普通升级不生成升级快照。新增迁移（包括纯数据修正）在首次迁移写入前调用 SQLite Backup API 一次。副本在实例数据卷 backups/pre-migration-*.sqlite3，登记为 upgrade-运行号.json。宿主核对 SHA256 后才放行。日常自动备份独立计算，可能因到期产生其他副本。
- 不复制 Source、PDF、笔记附件、凭据或其他业务目录。涉及外部文件迁移要单独处理。所有存量批量变更必须登记为新增的编号迁移，禁止修改已发布脚本。启动或迁移相关代码变更按 CI 提示更新仓库中的 `deploy/nas/docs/upgrade-review.txt`，声明不兼容或外部变更还须同步修改 nas_upgrade.release_info。
- 执行 /bin/sh update.sh status 查看 .nas-update/latest.json，按运行号查看同目录历史记录。保留该目录、旧镜像及对应升级副本，不要直接删除 .nas-release-hold、清理卷或强制重建。冻结结果不明时先核对实际容器、任务和标记归属。
- 已确认放行意图但命令中断时，使用 /bin/sh update.sh finish 复核镜像、解除本次维护并检查就绪。若仅 HTTPS 检查失败，先排查 DNS、端口、证书和代理。不要恢复旧库。
- 放行前普通候选失败时会尝试旧镜像配原库。中断后检查状态，再手动执行 /bin/sh update.sh recover。该命令可能继续放行已验证的迁移候选，或切回兼容旧镜像。备份失败只有在明确记录尚未写库且旧库校验通过时才允许自动切回。若 Docker 证明本次迁移候选已创建且从未启动，模板、镜像及维护标记匹配，没有迁移备份登记，且旧镜像检查当前数据库通过，也可以自动恢复。首次接入、配置变化、无法确认归属或库状态的情况保留现场。
- 迁移已写入而候选失败时，先停止有问题的候选并隔离故障库及其 WAL、SHM。核对运行号、实例、旧版和副本 SHA256，用旧版在独立路径验证副本完整性与业务数据。确认没有放行后的新增写入，再由管理员安排恢复和旧版重建。不要将旧 WAL 或 SHM 与副本混用。升级备份不能恢复库外变更。

## 容器内部启动耗时

安装含计时功能的镜像后，用 `docker logs --since 10m investment-app 2>&1 | grep -F "[NAS启动]"` 查看。每行 + 秒数表示上一打点至当前打点的耗时，累计从放行后的业务初始化开始，至服务循环前结束。放行前的迁移事务与副本校验可查 `[NAS发布准备]`。主机的就绪等待还包含进程通信及轮询。自动备份到期时，副本校验有单独的起止标记。

## 同时更新 Compose 配置

只使用可信的本站模板和升级包。保留正在使用的 compose.yaml 和 .env，复制 compose.yaml 为同目录的 compose.next.yaml，编辑副本。不要把含展开后环境变量的 config 输出保存成模板。限制待用文件和 .nas-update 的访问权限。

1. 允许调整已有 investment 日志轮转 max-size（1m 至 99m）、max-file（1 至 9），或完整启用下述雪球配置。已启用沙箱的实例也可显式切换到兼容模式。其他有效配置须保持一致，包括代理、网络、用户、权限、调度、数据卷及 NAS_IMAGE 插值。
2. 执行 `/bin/sh update.sh check`。脚本对照当前环境、候选镜像与探测镜像下的 Compose 解析结果，检查现有容器仍与现场配置匹配。存在待用文件期间 scheduled 暂缓，restart 忽略待用文件。
3. 执行 `/bin/sh update.sh update`。即使镜像未变，也会冻结服务、停机复核并原子切换配置。旧模板保存为 `.nas-update/<运行号>.compose.yaml`。验证并放行成功后清除内容仍匹配的待用文件。
4. 普通升级放行前失败，自动尝试恢复旧模板及原镜像，保留待用文件供修正。查看 status 确认 rolled-back，取消变更时移走待用文件。中断后按上文 recover 操作。配置漂移、旧引用失效、备份不符、迁移已写库或进入放行阶段时，不强制降级。

### 可选雪球挂载

在 Linux 宿主执行 `python3 tools/xueqiu_init.py /volume1/docker/investment/instance`，参数使用现场实例路径。将对应叠加文件中的环境开关和独立读写绑定合入站点的 compose.next.yaml。保留现场 AI 开关、HTTPS_PROXY、ai-private 挂载、反代、调度和镜像引用。

- 无 seccomp 的群晖使用 `compose.xueqiu-compat.yaml`。设置 `INVESTMENT_XUEQIU_CHROMIUM_MODE=compat`，保留原 `no-new-privileges:true`，移除应用服务的任何显式 seccomp 配置。候选镜像也须包含兼容模式。
- 支持自定义 seccomp 且已验证 Chromium 沙箱的主机可使用 `compose.xueqiu.yaml`。默认 Chromium 沙箱开启，自定义 JSON 使用 `test/xueqiu-seccomp.json` 的宿主绝对路径。

预检使用 Docker 报告的安全选项检查 seccomp，核对专用目录属主及权限，并在禁网且无业务挂载的临时容器内用候选镜像启动 Chromium。通过后才能冻结旧容器。放行前再次检查业务容器内绑定与权限。账户窗口活动时先完成或取消并等待浏览器释放。详见[雪球账户与隔离范围](https://github.com/kingfxx/a-stock-analysis/blob/main/deploy/nas/docs/DEPLOY.md#雪球账户本机验收阶段)。恢复到新根目录时保留旧实例，另行核对密钥与数据库，再重新登录。
