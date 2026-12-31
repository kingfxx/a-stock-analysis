# NAS 部署与维护

群晖现有实例日常升级见 [P9 一键更新、首次接入及恢复](../UPDATE.md)。下面的断网、资料迁移和完整快照演练有各自独立的适用范围。

## NAS 无网演练（P1–P2）

本机及 CI 演练配置统一在 [test/](../test/)，代理覆盖文件与 nginx.local.conf 要放在同一目录。群晖模板仍为 [compose.synology.yaml](../synology/compose.synology.yaml)，群晖实际运行文件仍叫 compose.yaml。

当前模板仅用于 Linux amd64 临时卷。Windows Docker Desktop 已完成本机演练，群晖挂载和实机启动尚待验证。不要挂载 Windows 工作目录、真实快照或凭据，不要配置反代。Windows 仍用原托盘或 app.py。

## 构建

仓库根目录执行，要求 BuildKit 支持 Dockerfile 专用忽略文件。先确认工作区仅包含要验证的源码和资源。构建依赖需要联网，最后一层自检禁网。

```sh
docker build --platform linux/amd64 -f deploy/nas/image/Dockerfile -t investment-local:isolated .
docker history --no-trunc investment-local:isolated
python deploy/nas/tools/smoke.py --image investment-local:isolated
```

使用本机 Docker 上下文。smoke.py 使用独立 Compose 项目和临时目录，自动准备卷标识，验证缺挂载、错误实例、缺库、重复初始化、实例锁、HTTP 隔离、重建和合成库导入。脚本会在 128 KiB 临时内存盘上触发 SQLite 空间不足，在测试容器中模拟工作、制造健康检查失败，并对该容器发送 SIGKILL 验证中断恢复。正常停机使用 Compose stop 和 SIGTERM。脚本结束会清理本轮容器和临时卷。

若宿主机需代理才能访问 Docker Hub，Buildx 客户端可能还需要在当前终端单独设置 HTTPS_PROXY，值取本机实际 HTTP 代理地址，不写入部署配置。

基础镜像固定为 Python 3.11 slim bookworm 的 amd64 清单。Linux 版本清单的生成命令如下。只有 AkShare 的 jsonpath 缺少 wheel，允许从源码构建。未锁定 apt 包和构建工具版本。

```sh
uv pip compile requirements.txt requirements-shipping-ocr.txt --python-version 3.11 --python-platform x86_64-unknown-linux-gnu --only-binary :all: --no-binary jsonpath --no-header --no-annotate --output-file deploy/nas/image/requirements-linux.txt
```

## 隔离启动

在独立演练目录放置从 test/ 复制的 compose.yaml 和由 test/.env.example 填写的 .env。NAS_ROOT 须为独立本地绝对路径。在其下事先创建 data、notes、config、secrets 四个不同的目录。使用非 root 账户的数字 UID/GID，授予 data、notes 读写权限，config、secrets 只读。不要放入真实秘密。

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

## P3 构建与公开镜像

[工作流](../../../.github/workflows/nas-image.yml) 面向公开源码仓库和公开 GHCR 包。仅允许仓库所有者在原仓库运行。main 普通推送先检查 Dockerfile、专用 Docker 忽略文件及 NAS 构建上下文。仅修改测试、文档、.gitignore 或未纳入上下文的辅助脚本时，检查结束后跳过镜像构建。其他分支与 PR 不发布。工作流日志、缓存及制品应按公开内容处理，禁止放入真实配置、数据、账号及 NAS 登录信息。

main 校验通过后发布固定 sha-提交号，复查远端摘要并回拉。已有 SHA 只有与验证镜像 ID 一致才可复用。main 之后的推送若改变镜像输入，旧构建跳过 nas-stable 晋级。发布标签和手动构建不修改通道。验证任务另生成独立的 nas-updater 安装包。

本地历史安装包存放在 [artifacts/](../artifacts/)。从仓库根目录执行 `python deploy/nas/tools/updater_bundle.py deploy/nas/artifacts/nas-updater-next.zip` 可生成当前安装包。脚本不会覆盖已有文件，重新打包时请使用新版本文件名。

1. 在 GitHub Actions 的 NAS image 选择 Run workflow 和 main。默认只验证。显式勾选 publish 后，验证通过才会发布 sha-加完整提交号的测试镜像。正式版仅由新建的 vX.Y.Z 标签触发，目标提交必须在 main 历史内。不要移动已发布标签。
2. 验证任务不授予写包权限。BuildKit 从仓库根构建 linux/amd64，校验 OCI 标签、运行资源、镜像历史和非 root 用户，容器内断网运行专项测试并执行临时卷演练。发布任务从缓存加载，镜像 ID 不匹配时重新验证。构建令牌由 GitHub 颁发，无需把 NAS 凭据保存到 GitHub。
3. 只允许向已存在且关联本仓库的公开包写入。包不存在、无法读取权限、包未公开、无法取得匿名拉取令牌或无法排除版本冲突时，均在登录 Docker 前停止。工作流不负责首次建包。请勿重跑旧版发布任务。发布后复查包关联与 public 状态，核对远端摘要，使用独立的空 Docker 配置验证匿名按摘要拉取。若写入后验收失败，先检查已有版本及访问权限，不要盲目重推或删除。发布与清理共用包级并发组，请限制其他写包凭据。
4. 成功后下载配套制品，保留期 7 天，仅含 manifest.json、compose.yaml 和 .env.example。镜像不进入制品。清单保守限定为本次验证的数据库结构版本。上传制品后按 GHCR 创建时间保留最近 10 个带 SHA 标签的镜像版本。清理只删除较旧且仅带完整 SHA 标签的版本，保留 vX.Y.Z 正式标签、nas-stable、其他别名、无标签版本和本次发布的摘要。自动清理使用仓库的包管理员权限。长期回退应选用正式版本并独立保存摘要、清单与模板。缓存可丢弃。用量与预算在 GitHub Billing 中核对，不保证长期零费用。
5. 在与发布提交匹配的可信源码目录中运行下列只读核验，用工作流摘要中单独核对的值替换参数。当前 Compose 文件应不含明文秘密。命令逐字节校验仓库、提交、版本、镜像摘要、数据库范围及文件哈希，并输出模板差异，不会读取、覆盖实际 .env 或自动替换容器。

```sh
python deploy/nas/tools/release.py verify BUNDLE_DIR --revision GIT_SHA --digest sha256:HEX --schema 66 --current-compose CURRENT_COMPOSE
```

NAS 可匿名读取公开镜像，无需 GitHub 令牌。更新器解析 nas-stable 后按固定摘要安装。Actions 不连接 NAS，不执行升级和回退。

## P4 本机 HTTPS 演练

`compose.proxy.yaml` 是本机回环演练的可选覆盖文件。原 `compose.yaml` 单独运行时仍断网、无宿主端口并拒绝业务 HTTP。合并覆盖文件后，应用继续使用 `network_mode: none`，Nginx 通过专用 Unix 套接字访问应用，宿主仅发布 IPv4 回环 HTTPS。该模板供本机验收，群晖与公网均需独立验收。

```sh
python deploy/nas/tools/proxy_smoke.py --image investment-local:p4 --port 8768 --openssl openssl
```

演练前构建上面指定的本机镜像，并预拉取覆盖文件中固定摘要的 Nginx 镜像。演练生成短期测试证书、合成密码及可清理的 Compose 项目，验证完成后删除该项目的卷和证书，宿主无需信任测试证书或修改 hosts。

手工演练时，沿用四卷登记步骤，另设 `NAS_ORIGIN=https://investment.test:8768`、`NAS_HTTPS_PORT=8768` 及 `NAS_TLS_ROOT`。TLS 目录需要匹配主机名的 `fullchain.pem`、`privkey.pem`，应由宿主限制读取。应用与代理固定使用 UID/GID 65532。使用 Nginx 镜像中的固定代理配置，应用专用凭据卷仅挂载给应用。凭据卷单独保管，业务数据库备份不含管理员密码散列及会话。

```sh
docker compose -f deploy/nas/test/compose.yaml -f deploy/nas/test/compose.proxy.yaml run --rm --pull never investment create
docker compose -f deploy/nas/test/compose.yaml -f deploy/nas/test/compose.proxy.yaml run --rm --pull never investment auth-init
docker compose -f deploy/nas/test/compose.yaml -f deploy/nas/test/compose.proxy.yaml up --pull never -d
```

首次管理员密码由本地终端双次输入，至少 15 字符，无初始默认值。登录后点主页面侧栏的「NAS 会话」可注销本设备。会话闲置 30 分钟或登录满 12 小时失效，重启或恢复重绑撤销全部会话。需更换或找回密码时停止应用，使用相同 Compose 配置运行 `auth-reset`，再启动服务。管理员密码与令牌不写入真实 `.env`、命令参数或镜像。

代理限制 16 个并发请求，一般请求体上限为 8 MiB。数据库备份上传端点使用 4 GiB 上限并流式转发，代理剥除客户端转发头。仅允许浏览器私有缓存返回 200 且版本校验通过的持仓脚本和样式、公共主题与布局、Plotly，期限一天。其他响应（包括页面、登录和持仓接口）均为 no-store。更新时需用[仓库正式代理模板](../synology/nginx.synology.conf)更新宿主机挂载的 nginx.synology.conf，再重新加载代理。业务版本、凭据与真实 TLS 私钥各自管理。

登录管理员可在后台维护恢复数据库、整理空间、清理个股资料、管理取消关注并执行、配置或恢复来源归档。数据库恢复先校验备份，再确认替换并生成回退备份。恢复保留本实例现有巨潮等来源的限速和冷却记录，重载后需要重新登录。定时归档计划可保存，实际执行取决于 `NAS_SCHEDULES`。笔记目录使用部署挂载。

## P5 一次性快照迁移与本机演练

从仓库根目录运行以下命令。示例使用已停机的合成数据目录，输出路径的父目录应已存在，输出目录必须不存在。

```sh
python -m deploy.nas.tools.migration export --data SAMPLE_DATA --output NEW_BUNDLE
python -m deploy.nas.tools.migration verify --bundle NEW_BUNDLE --manifest-sha256 EXPORT_DIGEST
python -m deploy.nas.tools.migration stage --bundle NEW_BUNDLE --output NEW_NAS_ROOT --manifest-sha256 EXPORT_DIGEST
```

正式迁移应先安全停止源应用，确认没有外部采集进程或编辑器在改数据库、归档及笔记。导出取得源实例锁并核对活动状态。校验结束后即可恢复原端运行。将导出显示的清单 SHA-256 单独保管，用它校验传输后的文件夹。快照清单含业务路径、文件哈希和历史路径，和数据库、文件目录一样只在本地受限位置保存。

日常查阅场景可在导出时加 `--mode minimal`。精简包带 SQLite、`collection_sources`、`company_reports`、`portfolio_sources`、`research_reports` 和单独的 `notes`。验证、暂存和容器登记自动识别清单格式，仍需同一清单摘要和支持该格式的镜像。精简模式保留数据库里的历史引用，将省略的旧来源记录为 `excluded`。随包迁移的财报、持仓凭证、公共来源和笔记继续验哈希。需要携带旧原文、额外验收文件或历史备份时，使用默认完整模式。已登记的精简实例在运行宿主备份工具时继续使用精简清单。

工具从同一份数据库快照确定正式财报原件、解析和公共来源证据。配套保留笔记及支持的附件、行业和市场原始文件、持仓凭证、研报及本地业务缓存。公共来源 ZIP 按登记验证成员和原文双层哈希。市场财务、季度价格和持仓凭证中已登记的当前引用缺失会停止导出。用 `--verification-file verification/samples/相对文件` 补选验收资料，用 `--history-backup 相对备份.sqlite3` 逐个选取历史备份。后者进入暂存根 `history/`，应用从这次迁移生成的 `data/` 挂载中看不到这些备份。

历史旧绝对路径保留在原数据库。清单 `legacy` 项记录是否通过相对位置或留存哈希找到本地证据。历史缺件须人工核对清单后，在 `stage` 显式带上 `--accept-legacy-gaps`，源发布记录和事实仍保留。源令牌、ACL、运行锁、临时缓存和服务认证卷不随快照迁移。迁移只进行一次，应用版本更新之后不再覆盖 NAS 数据。

把 `NAS_ROOT` 指向传输后的暂存目录，再使用同版本镜像完成首次初始化。

- `import-snapshot` 校验目标目录中已复制的 SQLite、笔记和资料。校验通过后写入实例登记标记，应用启动时会检查这些标记。首次登记成功后，沿用同一个实例目录重启或重建容器时可以直接启动。
- `auth-init` 在登记成功后设置股票系统的 NAS 管理员密码。启用 HTTPS 代理时，沿用登记时的项目名和 Compose 文件，运行 `run --rm --pull never investment auth-init`，再启动项目。在交互终端输入两次，密码至少 15 个字符，密码哈希保存在独立的认证卷里。
- 两条 `run --rm` 命令各自启动一个临时容器，命令结束后 Docker 会清理该容器。登记标记、迁移数据和认证卷继续保留。

基础模板的首次登记和启动命令如下。

```sh
docker compose -f deploy/nas/test/compose.yaml run --rm --pull never investment import-snapshot
docker compose -f deploy/nas/test/compose.yaml up --pull never -d
```

基础模板下复制的日程配置保留，服务仍不领取计划槽位，不联网、不导入旧缓存。配合 P4 代理时沿用独立认证卷及其初始化步骤。Windows 的笔记依照原配置读取，NAS 使用 /notes。股息预测参数在当前股票及财年的预测卡片，用「导出参数」生成 JSON，再在新站点同一股票及财年下使用「导入参数」。文件只含该卡片本地参数，已有参数须确认覆盖，主题和页签继续按站点保存。

开发验收使用 `tests/test_nas_migration.py` 的合成样本。设置环境变量 `NAS_MIGRATION_IMAGE=investment-local:p5-rehearsal` 后运行该测试文件，额外覆盖临时 Docker 导入、重启、笔记分离及双端各自恢复。

## P6 断网专项验收

群晖独立采集使用 [compose.synology.yaml](../synology/compose.synology.yaml)。把 [nginx.synology.conf](../synology/nginx.synology.conf) 放到 `NAS_NGINX_CONFIG` 指定的位置，使用本机导入的应用和 Nginx 镜像。设置 `NAS_ORIGIN` 和 `NAS_HTTPS_PORT` 以匹配访问地址，按需设置 `NAS_ROOT` 和 `NAS_TLS_ROOT`。模板启用手动采集，核对迁移库中的计划后可设置 `NAS_SCHEDULES=1`。群晖的实际域名和配置留在本地。

登录后的 NAS 页面可以查看或删除已保存的 Checklist 和经营判断历史，也可查看本地财报状态和研报 HTML。Checklist 和经营判断的手动生成可按下节启用。开启采集后，个股页支持首次建档、单股手动和全量刷新，航运预测支持按报告期准备财报，铝专题支持刷新报价。行业和指数任务统一从采集管理运行。Linux 航运 OCR 使用镜像内 RapidOCR，识别有冲突时保留原始证据供人工核验。

### 启用 ChatGPT 套餐、Checklist 和经营判断

先安装支持 NAS Checklist 的应用镜像，再在群晖实际运行的 `compose.yaml` 中修改 `investment` 服务。将 `INVESTMENT_MODELS` 设为 `"1"`，并新增独立的读写挂载。在宿主创建 `instance/ai-private`，目录所有者为 `65532:65532`，权限 `0700`。原有 `secrets` 挂载为只读，令牌刷新所用的目录单独挂载。更新工具继续使用这份 `compose.yaml`。

```yaml
      - type: bind
        source: ${NAS_ROOT:-/volume1/docker/investment/instance}/ai-private
        target: /var/lib/investment-ai
        bind:
          create_host_path: false
```

待正在运行的任务完成后，在群晖 Compose 目录执行 `docker compose stop investment`。从 Windows 仓库根目录运行下列命令，将示例 SSH 别名和群晖路径替换为实际值。SSH 用户须有运行该 Compose 项目的权限。

```powershell
python -m deploy.nas.tools.authorize_chatgpt -- ssh -T my-nas "cd /volume1/docker/investment && docker compose run --pull never --rm --no-deps -T investment ai-import"
```

在 Windows 浏览器确认授予套餐额度。授权工具通过标准输入交接令牌，群晖再用 `docker compose up --pull never -d investment` 启动。登录 NAS 后进入个股的 AI 设置，选择并保存模型，再手动生成 Checklist 或经营判断。两者共用已保存的授权和模型选择。经营判断所选模型需支持联网检索和严格结构化输出，生成历史可在各自入口查看。容器重启后重新登录 NAS 页面即可继续使用已保存的 ChatGPT 授权。若需要重新授权，先停止应用再执行同一导入流程。可在 ChatGPT 的应用授权管理中撤回权限。

`INVESTMENT_COLLECTION` 和 `INVESTMENT_MODELS` 同时为 `"1"` 时，登录后可在 Checklist 点击「准备财报资料」或「刷新财报版本」。点击后按单股向巨潮查询、下载和解析年报及中报。请求复用 NAS 的巨潮限速、冷却及来源归档。「生成 checklist」才消耗 ChatGPT 套餐额度。

本地 Docker 叠加 `test/compose.yaml`、`test/compose.proxy.yaml` 和 `test/compose.ai.yaml`。授权工具的 `--` 后可直接使用这组本机 Compose 参数加 `run --pull never --rm --no-deps -T investment ai-import`。本地使用独立 Docker 命名卷保存令牌，以便 Linux 在 Windows 宿主上仍能执行私有文件权限校验。验收用独立实例、端口和测试库。

可用下列命令模拟套餐刷新和重启前后生成。加上 `--business-judgment` 可验证经营判断的两阶段流程。换成 `--live-checklist` 会打开 Windows 授权页面并使用 ChatGPT 套餐额度。Checklist 真实验收使用合成股票资料执行两次生成，经营判断对验收股票执行一次联网检索和一次结构化分析。验收结束时会清理测试容器和卷。

```powershell
python -m deploy.nas.tools.proxy_smoke --image investment-local:nas-checklist-verify --port 8771 --openssl openssl --mock-checklist
```

[来源与限流作用域](source-scope.md)记录项目使用的身份、来源键和待验证的上游额度。基础模板默认断网并关闭采集和日程。

使用已构建的本地镜像和宿主机已安装的 pytest 运行。容器没有网络，只读取挂载的测试文件及离线样本，业务数据写入容器临时目录。

```sh
python deploy/nas/tools/offline_tests.py --p6 investment-local:p6-rehearsal
```

## 群晖离线更新应用镜像（原本地标签部署）

已使用 P9 固定摘要的实例不要直接照搬以下命令。必须先核对 .env 中的 NAS_IMAGE、实际镜像、数据库兼容性和未完成事务。离线手工替换不提供自动冻结和回退保护。

沿用当前 Compose 里的应用镜像标签 `investment-local:nas-collection-verify`。在 Windows 仓库根目录构建并导出新版应用镜像。

```powershell
docker build --platform linux/amd64 -f deploy/nas/image/Dockerfile -t investment-local:nas-collection-verify .
docker image save --platform linux/amd64 -o investment-nas-app.tar investment-local:nas-collection-verify
```

把 `investment-nas-app.tar` 上传到群晖的 `/volume1/docker/investment`。确认没有正在运行的采集、备份、恢复或导入任务后，在群晖终端执行以下命令。第一条 Docker 命令给旧镜像保留回退标签。

```sh
cd /volume1/docker/investment
docker image tag "$(docker inspect -f '{{.Image}}' investment-app)" investment-local:nas-previous
docker image load -i investment-nas-app.tar
docker compose -p investment stop investment
docker compose -p investment up -d --no-deps --force-recreate --pull never investment
docker compose -p investment ps investment
```

同标签导入后，重建会让应用容器使用新镜像。Compose、Nginx、`instance` 和认证卷继续沿用，首次迁移登记和管理员初始化无需重做。启动后检查登录、查询、笔记和采集状态。

可以直接重建。若新版会升级 SQLite 结构，旧镜像只保留旧版程序。数据库回退需要升级前备份。新版已写入数据时，恢复前先确认如何保留这些新写入。

## P7 本机升级、回退与备份

各阶段的当前验收结果见[部署进度](STATUS.md)。

从仓库根目录运行宿主工具。使用已经运行的 NAS Compose 项目、当前挂载根和该项目专用的外置工作目录。启用 P4 代理的项目同时传 `--proxy`，沿用原 HTTPS 和认证卷设置。当前及目标镜像均须提供 P7 生命周期接口。目标使用已在本机缓存的完整镜像 ID 或固定仓库摘要。工具仅连接本机 Docker socket，并核对现有容器的模板、挂载、隔离状态和镜像身份。

```sh
python -m deploy.nas.tools.maintenance upgrade --project PROJECT --root NAS_ROOT --work MAINTENANCE_ROOT --image sha256:IMAGE_ID
python -m deploy.nas.tools.maintenance status --project PROJECT --root NAS_ROOT --work MAINTENANCE_ROOT
python -m deploy.nas.tools.maintenance backup --project PROJECT --root NAS_ROOT --work MAINTENANCE_ROOT
```

升级时先冻结请求，确认空闲并停止旧容器，导出数据库、笔记附件、受支持的正式财报和来源归档。工作目录保存旧镜像、Compose 副本、快照清单、校验值和时间。关闭外部编辑器和维护脚本后再启动该流程。候选启动一直处于维护状态，验证数据库和运行状态后才开放写入。

候选在放行前启动失败时，数据库和业务文件仍一致可在原卷启动旧镜像。需要恢复快照时，工具创建同级新目录并登记旧版本，失败版本的卷保持原状。以状态中的 `active_root` 为后续操作的目录。进程在放行中断后用同一项目和工作目录运行 `finish`，并使用状态中的活动目录。一旦记录写入可能开放，`rollback` 会拒绝，当前资料继续保留。

单独恢复到新目录的命令如下。用日志中的 `backup_sha256` 核验快照。恢复目录使用独立实例 ID，先按 P5 流程运行 `import-snapshot`，再在隔离的 Compose 项目验收。认证凭据和 TLS 材料各自保管。

```sh
python -m deploy.nas.tools.maintenance restore --bundle SNAPSHOT --manifest-sha256 BACKUP_DIGEST --output NEW_ROOT
```

独立备份使用短维护窗口生成完整快照。当前工具保留每次快照和日志，备份设备、定期任务、文件增量和保留策略待实机验证。验收可设置 `NAS_P7_BASE=investment-local:p6-rehearsal`，使用 `tests/test_nas_maintenance.py` 在本机 Docker 验证升级、失败恢复和放行后写入保护。

## 雪球热度

镜像内置 Debian Chromium、中文字体和 Playwright 1.58.0。群晖 Docker 无 seccomp 时，使用 [compose.xueqiu-compat.yaml](../synology/compose.xueqiu-compat.yaml) 的兼容模式。其他环境保留浏览器沙箱，[compose.xueqiu.yaml](../synology/compose.xueqiu.yaml) 可在已验证的宿主上配合自定义 seccomp 使用。专用目录绑定到 /var/lib/investment-xueqiu。升级保留 profile 和密钥，重建后先验证登录，再按既有授权决定是否启用雪球日程。目标群晖仍需实机验收。详见[雪球热度](../../../docs/xueqiu-heat.md)。

### 雪球账户（本机验收阶段）

基础模板无需新增目录。启用时先完成现有实例登记，再在 Linux 宿主以有权创建目录和设置属主的身份执行 `python3 tools/xueqiu_init.py /volume1/docker/investment/instance`。参数为实际 NAS_ROOT 的绝对路径。工具校验 instance-id 与三份 .nas-target，仅创建缺失的 secrets/xueqiu 和 profile，并在创建后显式设置属主和 0700，以处理 DSM 上 mkdir 权限受继承影响的情况。已有目录或密钥类型、权限、属主异常时停止，由管理员核对 DSM ACL。

| 宿主目录 | 容器路径 | 权限 |
| --- | --- | --- |
| secrets | /run/secrets | 原有只读 |
| secrets/xueqiu | /var/lib/investment-xueqiu | 独立读写，65532:65532，0700 |
| secrets/xueqiu/profile | 上述挂载内的 profile | 65532:65532，0700 |
| secrets/xueqiu/author-v1.key | 上述挂载内的同名文件 | 65532:65532，0600 |

兼容模式下，登录、账户检查和采集沿用同一个无头 Chromium 持久化 profile。业务容器保持 65532:65532、no-new-privileges、cap_drop ALL、只读根和专用绑定。浏览器使用环境变量白名单与独立临时 HOME，网页仍按各自用途约束请求，登录帧与操作经原匿名管道传递。既有实例按[配置升级说明](../UPDATE.md#同时更新-compose-配置)修改 compose.next.yaml。

兼容模式关闭 Chromium 自身沙箱。在与应用共享 UID、网络和挂载的容器中，若网页漏洞导致浏览器执行任意代码，同 UID 可读的 AI 凭证、代理或认证文件、雪球凭证仍可能被读取，可写的数据库、笔记及私有挂载也可能被修改。只读挂载限制写入，临时 HOME、请求白名单与环境变量白名单可缩小正常浏览器活动范围。群晖仍需确认 AppArmor 实际生效和 DSM ACL 的最终访问权限。

普通业务备份不包含专用目录。历史库迁移前单独加密备份原匿名化密钥，解密后在受保护目录校验历史版本，密钥不匹配禁止采集。禁止复制 Windows profile。重建后重新检查登录，必要时在 NAS 独立扫码。回退保留目录及密钥，不将旧 Chromium 强行指向不兼容的配置。

隔离实验使用 test/account.Dockerfile 叠加本地已有的 investment-local:xueqiu-integration 镜像。test/xueqiu_account.py 仅供离线临时 Linux 绑定目录，要求专用 xq-offline-test 标记。test/xueqiu_live.py 会访问真实官方登录入口，只在本人准备扫码时执行，使用 Windows Docker Desktop、临时 Edge、合成管理员、回环 HTTPS 和一次性实例，默认结束后清理临时容器及凭据。显式指定 --rebuild-601919 会重建业务容器并仅验证 SH601919 默认讨论第 1、2 页，保留隔离的凭证卷及实例卷。该模式只记录脱敏来源与统计，不发布整日覆盖。每次启动此脚本会创建新的随机测试实例。真实登录及采集需要事先授权。
