# NAS 雪球登录管理与凭证持久化

基线 eb9971f。独立任务，单代理。用户已确认 C，业务容器内按需启动独立登录子进程，仅本机隔离验证。已确定的宿主目录不再选型。

## 现状和边界

- 采集管理 maintenance.js → http/routes/maintenance.py → collection/collection_management.py 手动及定时 → xueqiu/operations.reserve → daily_process → worker.execute → Browser、Source、pipeline → storage。现有 check 会查榜，账户检查应独立，不能写榜或推进覆盖。现有 stock-workers 共享锁和 Browser 内异步锁都不能独占 profile。
- browser.py 选择 Windows 专用路径或 NAS 固定路径，已有无头沙箱、页面导航和 CDP 逐请求控制。source.require_login 读取页面账户信号。缺目录、挂载错误、未确认登录目前都可能抛 LoginRequired。登录交互需要独立的网络规则，不能放宽采集白名单。
- worker.secret_key 有历史时拒绝缺钥，已有文件只检查长度。pipeline 用 SHA-256 前 16 个十六进制字符作版本，storage 可登记新版本。复用 068 的 xueqiu_posts.key_id 和 xueqiu_author_keys.version，不改表。
- 不调整热度页面、评分、07:00、榜单与关注股复用、历史窗口、去重修订、同日排名或定时授权。保留 Windows 系统 Chrome、路径优先级和持久化状态，NAS 专属交互不在本机开放。禁止读取真实凭据进行测试。

## 拟实施顺序和职责

1. 部署基础。deploy/nas/compose.xueqiu.yaml 替换命名卷，保留 compose.synology.yaml 无雪球路径。tools/nas.py 管理启用检查，新增宿主预检及幂等初始化工具。沿用 Volumes.identity、.nas-target、.nas-volume。检查 tools/maintenance{,_docker}.py、migration{,_files,_evidence}.py、synology{,_docker}.py、release_state.py、updater_bundle.py、update.sh 的实际调用，按需调整身份、挂载、维护冻结和单容器回退。核查 Dockerfile、忽略清单、audit_image.py 与发布包边界。
2. domains/xueqiu 新增 profile_guard.py 管理路径、权限、跨进程锁与密钥一致性，account.py 管理状态和操作，纯信号分类与网络分离。worker、operations、collection_management 共用准入。browser/source 复用导航和正向登录信号，pipeline/storage 校验版本。来源仍由 RequestCollector 负责。领域不导入 HTTP。
3. 按获批方案验证最小交互原型。采用 C，领域 account.py 管理会话与管道，login_worker.py 独占 profile，使用现有 Playwright、受限页面和内存帧。登录及采集共用文件锁和来源冷却。application.py 注入服务，runtime.py 接入退出、恢复、维护清理，沿用单调度器。协议版本不一致禁止登录。
4. http/routes/maintenance.py 接入账户子路由，必要时拆独立模块，dispatch.py 注册。http/nas_access.py 明列启用后的写路径，沿用 server.py 和现有维护门禁。状态 GET 仅读本地，检查、启动、交互、完成、取消、退出均显式同源 JSON POST。web/features/maintenance/maintenance.js 雪球卡片接入，按需分文件并更新 web/asset-map.json、模板和维护样式，复用 research-theme 变量及两种主题。
5. 同步 docs/xueqiu-heat.md、docs/collection-management.md、deploy/nas/README.md、UPDATE.md、STATUS.md 和代码导航。说明只写已验证行为，保留未验项目。

## 验收顺序

- 隔离库和临时 profile 测分类、无网络 GET、错误密钥零写入、并发抢占、定时与手动冲突、异常退出、跨进程冷却、原有采集及 Windows 路径回归。按影响运行维护路由、鉴权、来源边界、升级工具测试。浅深色检查按钮、错误提示和状态时间。
- 本机 Docker 独立项目使用 Linux 文件系统、临时实例和测试证书，先离线复跑 test/xueqiu_sandbox.py，再检查实际持久化浏览器的 chrome://sandbox。验证父路径写失败、子路径写成功且同一文件可见、缺挂载、错实例、链接、错误 uid/gid/mode、密钥权限、无功能旧实例。分别演练新建、导入、升级、重启、重建、失败回退、恢复新根目录。核对备份清单、测试密钥版本和 profile 保留。
- 扩展 tools/proxy_smoke.py 与 test/ 隔离夹具。模拟首次、检查、失效、重登、退出、扫码及输入、异常断网、取消、关窗、超时、撤销、跨会话、重放、内网访问、缓存和日志泄露。核查无监听端口、无残留浏览器、沙箱、空闲和峰值、升级中的活动门禁。比较镜像共享层及实际增量、CPU、内存、帧延迟。
- 模拟通过后由用户完成真实官方登录，先仅验证账户和重建后无头状态。真实采集另行说明范围，建议只执行一次现有 check，不采讨论、不回填。目标群晖内核与 ACL 另验。本地通过后再编制正式变更单，核对实际配置、备份恢复、镜像摘要、旧配置和回退点。未经授权不接触生产、不迁移、不启用定时、不推送。

## 浏览器传输层复核（用户补充）
对照相邻项目 BrowserSession，保留系统浏览器、专用持久化配置和 headless=True。登录与采集共用按实际浏览器版本生成的桌面 UA。初次页面导航接入 RequestCollector 和脱敏状态证据，官方页面交互限于认证用途。核查个股 /S/SH601919 的页面导航、首屏 10 条讨论及下一页，保持既有 20 条分页和业务口径。真实容器只验证登录入口，拒绝即停，不用 Windows 会话代替。

## 用户追加真实重建验收
在新的本机隔离实例中登录，保留独立 Linux 凭证卷和数据卷。删除并重建业务容器，核对新旧 ID 与绑定来源。新容器首次来源导航仅 SH601919，观察页面默认的第一页讨论，禁止补发 20 条、翻页、热榜和回填。使用公共预算与 metadata_only，结果仅汇总。测试后停服务，保留隔离卷。
用户追加翻页验证，范围修订为只查 SH601919 页面默认第 1、2 页，不增大每页条数，独立核对登录信号及帖子差集。
验收反馈：管理页轮询需保留验证阶段并显示等待时长，避免长时间仅提示正在处理。限速保持不变。
两页验收通过后按用户要求优化：仅对账户验证评估首页正文与内联账户信号，保留公共请求预算、拒绝判定和证据。核对真实验证耗时与请求数，采集会话保持原脚本和分页链路。


## Compose 配置升级

扩展 DSM 一键升级。手动预检同目录 compose.next.yaml，仅允许日志轮转参数和受控雪球挂载。保持运行实例漂移校验，冻结停机后原子切换，普通升级放行前失败恢复原模板与旧镜像。验证同镜像变更、拒绝越界配置及隔离 Docker 升级和回滚。


群晖 Compose v2.20.1 实测叠加配置输出重复安全项及乱序挂载。仅在 tools/compose_update.py 的 preflight → validate 比较前处理，测试等价配置和真实越权差异。不新增状态，不改变事务和镜像。

现场 seccomp 启动失败。准备本地单次恢复工具，复用 Synology、维护锁、配置指纹、release-plan 和 Update.rollback。仅针对指定事务和从未启动的容器，原库与旧镜像兼容才允许恢复，模拟验证异常拦截。

按用户要求调整为继续升级目标镜像，恢复原模板以停用雪球自定义 seccomp 和挂载，沿用持锁、备份、迁移与放行检查。单次脚本放本机交付目录，模拟验证。

## 群晖 Chromium 兼容模式续作

- 当前基线 9433d34。已核对维护账户 → account → login_worker，以及采集 worker → source → BrowserSession 两条路径。统一在雪球领域生成持久化 Chromium 启动参数，将显式 NAS 兼容开关传给登录子进程，保留原 profile、headless、UA、来源准入与个股导航分页。缩小浏览器继承的环境与默认写入目录。无 Chromium 沙箱时同 UID 文件权限仍共享，记录对业务库、笔记、账户和模型凭证的影响及群晖隔离边界。
- 宿主工具保持原 Compose 等价比较和运行挂载检查。为兼容启用单独维护受信模板，保持非 root、只读根、no-new-privileges、cap_drop 和绑定权限，无任何 seccomp 覆盖。预检在停机前核对 Docker 能力、候选镜像、目录及离线浏览器启动；保留原沙箱配置路径。拉取阶段定期输出等待提示，保留摘要校验和超时。初始化只对新建目录显式设置 0700。
- 在原升级事务复用维护标记、Compose 及镜像身份和旧库 release-plan。迁移候选从未启动时，仅在完整 Docker 状态、候选身份及无迁移写入证据一致时退回；迁移已运行或证据不足保持现有冻结与恢复边界。无需新增表、路由或运行状态服务。
- 验证仅用本机隔离 Docker 和保留的测试会话，核对启动安全属性、账户、重建、SH601919 页面及第 2 页、同镜像升级与候选失败恢复。针对群晖差异另外记录需实机验收内容。验证后提供解压态工具和站点 compose.next.yaml，保留 AI、代理和调度设置。按授权不连接正式 NAS，不提交、推送或发布。

## 已获授权的镜像发布

首次推送后，Actions 在产物构建完成后的镜像验证中止。已核对离线验证从独立目录导入 `compose_update`，缺少其新依赖 `xueqiu_init.py`。将依赖纳入离线测试夹具，并在 NAS 镜像构建的非 root、断网阶段运行现有 Chromium 兼容探针，让发布验证覆盖实际镜像里的浏览器。使用本机缓存镜像验证探针与离线夹具后，以普通追加提交触发 nas-stable 发布。实机预检与部署仍待确认。

### NAS 采集管理限速保存

维护页向既有采集管理接口发送 POST，当前在 `http/nas_access.py` 的采集写入白名单处被拦截。将精确保存路径加入现有采集能力，沿用同源、会话、JSON 和采集开关门禁。路由仍调用 `CollectionManagement.configure_rate`，限速事务继续由 `collection_rate_limits.save` 管理参数、运行中拒绝及下一任务生效。定向验证 NAS 门禁和限速保存，不连接正式 NAS。


### 雪球登录失效邮件提醒

DSM 计划任务从宿主机读取现有账户状态。用户已选择 DSM 任务计划内建邮件通知。`deploy/nas/synology/scripts/xueqiu-login-notice.sh` 在确认失效且需要人工登录时，以非零退出码和固定提示触发异常邮件。独立标记防止重复提醒，重新登录验证成功后重置。验证正常、明确失效、重复检查、重新登录和再次失效，以及注销和不确定状态。脚本可复制到现有 NAS 部署目录作为 DSM 内联任务模板，无容器改动。
