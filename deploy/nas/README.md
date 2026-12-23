# NAS 无网演练（P1–P2）

当前模板仅用于 Linux amd64 临时卷。Windows Docker Desktop 已完成本机演练，群晖挂载和实机启动尚待验证。不要挂载 Windows 工作目录、真实快照或凭据，不要配置反代。Windows 仍用原托盘或 app.py。

## 构建

仓库根目录执行，要求 BuildKit 支持 Dockerfile 专用忽略文件。先确认工作区仅包含要验证的源码和资源。构建依赖需要联网，最后一层自检禁网。

```sh
docker build --platform linux/amd64 -f deploy/nas/Dockerfile -t investment-local:isolated .
docker history --no-trunc investment-local:isolated
python deploy/nas/tools/smoke.py --image investment-local:isolated
```

使用本机 Docker 上下文。smoke.py 使用独立 Compose 项目和临时目录，自动准备卷标识，验证缺挂载、错误实例、缺库、重复初始化、实例锁、HTTP 隔离、重建和合成库导入。脚本会在 128 KiB 临时内存盘上触发 SQLite 空间不足，在测试容器中模拟工作、制造健康检查失败，并对该容器发送 SIGKILL 验证中断恢复。正常停机使用 Compose stop 和 SIGTERM。脚本结束会清理本轮容器和临时卷。

若宿主机需代理才能访问 Docker Hub，Buildx 客户端可能还需要在当前终端单独设置 HTTPS_PROXY，值取本机实际 HTTP 代理地址，不写入部署配置。

基础镜像固定为 Python 3.11 slim bookworm 的 amd64 清单。Linux 版本清单的生成命令如下。只有 AkShare 的 jsonpath 缺少 wheel，允许从源码构建。未锁定 apt 包和构建工具版本。

```sh
uv pip compile requirements.txt requirements-shipping-ocr.txt --python-version 3.11 --python-platform x86_64-unknown-linux-gnu --only-binary :all: --no-binary jsonpath --no-header --no-annotate --output-file deploy/nas/requirements-linux.txt
```

## 隔离启动

在独立演练目录放置 compose.yaml 和由 .env.example 填写的 .env。NAS_ROOT 须为独立本地绝对路径。在其下事先创建 data、notes、config、secrets 四个不同的目录。使用非 root 账户的数字 UID/GID，授予 data、notes 读写权限，config、secrets 只读。不要放入真实秘密。

管理者为新实例生成一次小写 UUIDv4，可用 `python -c "import uuid; print(uuid.uuid4())"`。首次启动前在宿主机创建以下单行 ASCII 文件，将所有 `<uuid>` 替换为该实例同一个值。标识都不随业务快照复制。即使引擎自动创建了缺失目录，应用也会因缺少标识拒绝启动。

| 相对 NAS_ROOT 的路径 | 内容 |
|---|---|
| config/instance-id | `<uuid>` |
| data/.nas-target | `data:<uuid>` |
| notes/.nas-target | `notes:<uuid>` |
| secrets/.nas-target | `secrets:<uuid>` |

在演练目录执行。检查展开后的四个路径、只读标志、非 root 用户、无端口、网络为 none。新建时 data 和 notes 仅可含上述预置标识。

```sh
docker compose config
docker compose run --rm investment create
docker compose run --rm investment check
docker compose up -d
docker compose logs investment
```

- create 仅用于两个空卷。改用预先准备的同版本合成测试库时，以 import-sample 替换 create。样本库文件名须为 stock_analysis.sqlite3。该命令校验数据库，不验证完整资料清单，不能用于真实迁移。
- 登记后两个卷各有 .nas-volume，角色必须和实例一致。重复初始化、标识异常、挂载丢失或数据库异常时停止。初始化中断留下的文件应保留排查，另选空目录重试。
- 重建只用 serve（默认命令）。check 离线检查容器、卷和迁移历史。服务仍执行本地恢复、完整性检查和自动备份，禁用调度、旧缓存导入、采集、模型和业务 HTTP。

## 存活、就绪与发布门禁

控制命令通过容器网络命名空间内的抽象 Unix 套接字访问主进程，仅交给有权管理容器的操作者。业务 HTTP 仍返回 503，未增加对外探针或控制路由。

```sh
docker compose exec -T investment python /app/nas.py live
docker compose exec -T investment python /app/nas.py ready
docker compose exec -T investment python /app/nas.py freeze
```

- live 检查控制进程能否应答。ready 还要求初始化已完成、监听循环有响应、挂载和库文件身份匹配、门禁开放、恢复状态正常、调度线程符合预期。不会反复运行数据库完整性检查。
- 仅当 freeze 返回 `ok` 且退出码为 0 时继续停机。它先禁止新请求和调度，再确认没有活动工作。返回 request、maintenance、restore、archive、backup、worker、sync、collection 或 analysis 时，等待相应工作结束。unavailable 表示无法确认可用，already-frozen 表示已有冻结，两者都应停止本轮发布。不要强杀或替其他发布者解除冻结。
- 冻结成功后 live 仍可用，ready 暂时失败。若放弃本次操作，在同一实例执行 `docker compose exec -T investment python /app/nas.py resume`，再确认 ready。冻结仅属于当前进程，重启后须重新检查。外部编辑笔记或直接访问数据库的工具不受应用门禁管理。
- 正常停止用 `docker compose stop investment`。SIGTERM 会关闭新工作准入，请求取消可取消的任务并等待收尾。已确认的换库完成后停机。停止宽限 5 分钟，超时可能被 Docker 强制终止。演练结束后可执行 `docker compose down`，保留宿主目录。
- Compose 使用 unless-stopped。ready 每 10 秒检查，超时 5 秒，启动宽限 60 秒，连续 3 次失败后由 Docker 标记 unhealthy。应用连续收到三次未就绪查询会记录警告。查看 `docker compose ps` 和 `docker compose logs investment`，核对卷、权限、磁盘、维护和恢复状态。单纯不健康不触发重建或卷清理。当前无外部告警推送。

本阶段未开放认证、真实快照、双端采集或生产发布。不得改为桥接网络或开放端口。

## P3 构建与私有镜像

[工作流](../../.github/workflows/nas-image.yml) 面向公开源码仓库和私有 GHCR 包。仅允许仓库所有者在原仓库运行，普通分支推送和 PR 不触发。工作流日志、缓存及制品应按公开内容处理，禁止放入真实配置、数据、账号及 NAS 登录信息。若以后允许外部 PR 运行工作流，应重新检查包的 Actions 访问权限和令牌权限。

1. 在 GitHub Actions 的 NAS image 选择 Run workflow 和 main。默认只验证。显式勾选 publish 后，验证通过才会发布 sha-加完整提交号的测试镜像。正式版仅由新建的 vX.Y.Z 标签触发，目标提交必须在 main 历史内。不要移动已发布标签。
2. 验证任务不授予写包权限。BuildKit 从仓库根构建 linux/amd64，校验 OCI 标签、运行资源、镜像历史和非 root 用户，容器内断网运行专项测试并执行临时卷演练。发布任务从缓存加载，镜像 ID 不匹配时重新验证。构建令牌由 GitHub 颁发，无需把 NAS 凭据保存到 GitHub。
3. 发布前检查版本冲突及匿名访问。首次创建依赖 [GHCR 的个人包默认私有设置](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。发布后复查包关联与 private 状态，核对远端摘要，验证匿名拒绝和授权按摘要拉取。若写入后验收失败，先检查已有版本及访问权限，不要盲目重推或删除。工作流按引用串行，不防范有独立写权限的外部客户端并发覆盖，请限制其他写包凭据。
4. 成功后下载配套制品，保留期 7 天，仅含 manifest.json、compose.yaml 和 .env.example。镜像不进入制品。清单保守限定为本次验证的数据库结构版本。独立保存当前及上个可用版本的摘要、清单与模板，在回退依赖解除前禁止清理。缓存可丢弃。用量与预算在 GitHub Billing 中核对，不保证长期零费用。
5. 在与发布提交匹配的可信源码目录中运行下列只读核验，用工作流摘要中单独核对的值替换参数。当前 Compose 文件应不含明文秘密。命令逐字节校验仓库、提交、版本、镜像摘要、数据库范围及文件哈希，并输出模板差异，不会读取、覆盖实际 .env 或自动替换容器。

```sh
python deploy/nas/tools/release.py verify BUNDLE_DIR --revision GIT_SHA --digest sha256:HEX --schema 66 --current-compose CURRENT_COMPOSE
```

NAS 未来拉取时单独使用仅获该包读取权的账号与 read:packages 范围的经典 PAT，遵循 [GHCR 认证说明](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)。凭据只交给宿主机凭据管理器，轮换后验证新凭据再撤销旧凭据。正式上线另行确认版本和部署权限，禁止使用 latest。P3 不连接 NAS，不执行升级和回退。
