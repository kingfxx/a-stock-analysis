# 进度

2026-12-30 · 本机隔离验收

- [x] 阅读项目协作、架构、采集、存储及主题规则，核对现有代码导航、NAS 镜像和运行挂载。
- [x] 核对采集管理注册与调度、请求预算和冷却、日频子进程、交易日历、研究入口、数据库维护链。
- [x] 将已验证的探索结果、未验证条件及建议默认值分别写入 PLAN.md 和 DECISIONS.md。
- [x] 按评审意见调整为雪球只存元数据、分析按需计算。确认公共 request 与 invoke 的证据处理存在差异，已列入实施与验收范围。
- [x] 本期限定到采集、存储、后台管理及 NAS 验收。分析与初版页面见[独立计划](../20261229_个股筹码评估雪球热度分析/PLAN.md)，可用离线样本先行预览，不阻塞采集。
- [x] 评审后重新核对代码与范围，先验证单容器权限、会话生命周期和逐请求预算。
- [x] 落实解析校验、迁移、证据及来源采集。
- [x] 接入采集管理、日程、取消和恢复。
- [ ] 完成针对性测试、NAS 验收和文档同步。

规划阶段仅做文档与静态检查，未执行项目测试、外部请求、数据库写入、镜像构建或 8765 重启。既有 AGENTS.md 与 docs/agent-rules/collection.md 的修改来自此前的雪球冷却调整。

## 第一步受阻 · 本机 Docker Desktop Linux

已复核 TASKS、tick、RequestCollector 及两份 Compose。基于本机 nas-business-verify 派生镜像，Playwright 1.58.0、Debian 12 Chromium 156.0.8078.159。只复现用户、能力、只读根、tmpfs 和安全选项，断网，无业务挂载，未在群晖上执行。

1. 同权限 unshare -Ur true 返回 Operation not permitted。
2. Chromium 显式启用沙箱首次报 No usable sandbox。补装 chromium-sandbox 再测，setuid helper 未获得 root，创建命名空间报 Operation not permitted，zygote 退出，进程返回 1。未进入页面加载。验证容器自动销毁。
3. 尚未验证登录、逐请求管控、资源占用和主服务响应，未访问雪球。未迁移、未注册、未重启。公共冷却需覆盖普通、并发和延迟恢复失败三条路径。

从项目根目录在 PowerShell 复现（需本地基础镜像）：

```powershell
Get-Content -Raw deploy/nas/test/xueqiu.Dockerfile | docker build --progress=plain -t investment-local:xueqiu-preflight -
Get-Content -Raw deploy/nas/test/xueqiu_sandbox.py | docker run --rm -i --network none --read-only --user 65532:65532 --cap-drop ALL --security-opt no-new-privileges:true --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 --entrypoint python investment-local:xueqiu-preflight -
```

## 自定义 seccomp 本机断网复测通过

官方 https://raw.githubusercontent.com/microsoft/playwright/v1.58.0/utils/docker/seccomp_profile.json 原件 SHA256 CC3E61CABDA6BBC1E53E54D27BA4D55A9D3BE829B6DD1A596F4A7B31B1CC7849。直接使用仍失败，定位到 sys_chroot("/proc/self/fdinfo/")。测试文件 deploy/nas/test/xueqiu-seccomp.json 基于该完整策略追加 chroot ALLOW，未保留诊断用 clone3 规则。复现命令：

```powershell
Get-Content -Raw deploy/nas/test/xueqiu_sandbox.py | docker run --rm -i --network none --security-opt seccomp=deploy/nas/test/xueqiu-seccomp.json --read-only --user 65532:65532 --cap-drop ALL --security-opt no-new-privileges:true --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 --entrypoint python investment-local:xueqiu-preflight -
```

退出 0，Chromium 156.0.8078.159 自报 Namespace、PID namespaces Yes、Network namespaces Yes、Seccomp-BPF Yes、TSYNC Yes、adequately sandboxed。启动到检查完成 0.722 秒，子进程 ru_maxrss 218896 KiB，非容器总峰值。未验证联网、登录、采集或群晖。

## 2026-12-30 采集与页面

- 本机实现采集管理、默认关闭的日历日 07:00 计划、来源设置、公共预算和冷却、子进程、事实迁移 067 和只读分析。8765 重启后检查迁移版本、目录识别、开关、HTML 与 JS。旧进程在 07:56 有一次交易日历子进程异常退出，日志不足以证明原因，没有重跑或改写该任务。
- 验证项目包括公共来源节流、限速配置、管理、日频子进程、HTTP 边界、镜像输入、隔离库历史与修订、热榜时限、双主题页面、范围去重和保存不执行。初次长路径沙箱及 Edge 环境失败改用短路径宿主隔离库，修复列表体积、旧测试替身和定时选项后复测通过。未执行无关全量。
- 隔离 Chrome 真实页面加载海控，确认默认 10 条全部列表和下一页，讨论切换后按 20 条档验证前两页合计 40 条，maxPage=50。首页登录标识、沪深 24 小时切换及 8 行可见热榜通过。实取晚于 07:15，未写正式历史榜单。
- 仅隔离验收库 2026-12-29 07:00 至 12-30 07:00。临时前三与海控分段使用 scan_pages，分别 22、10、16、5 页，409、168、305、77 条，75 次真实请求包含文档及脚本，均已登记且未归档正文。959 条均在窗口内，来源和批次关联正确，无重复键及外键错误。两条未知作者保留。未将试算导入日常库，未产生相对分。见 data/verification/reports/xueqiu-preflight/window.json、storage.json。
- 正式 Dockerfile 使用内置 BuildKit 前端完成 investment-local:xueqiu-integration 本地镜像。断网验证 Chromium 156.0.8078.159 沙箱、Playwright 1.58.0、空卷登录门禁、迁移 67 和零来源。未推送或部署。待群晖安全初始化登录卷、实际 07:00 两次调度、重建和完整历史验证。


- 08:38 通过采集管理 reserve → execute → 正式 worker 执行隔离 check，16 次请求、0 次重试，校验所选榜单数据逐行顺序，退出 0，榜单表仍为 0 行。早期 301 调试记录已更正为跳转未确认，早期未通过切换验证的临时响应已标记解析失败。

修正手动和定时名单多选框裁切。复用复选下拉菜单与折叠名单，隔离测试验证去重和保存，宿主 8765 在 1440、390 宽度检查两个菜单均未溢出。
修正较快模板与默认相同的问题，手选较快沿用个股档，保存后生效。修正5分钟冷却提示，Edge 切换及宿主接口确认通过。
方案 A 已接入并通过 5 项窗口与评分相关测试。8765 手动增量一次复用 09:43:20 的 8 行榜单，12 月 29 日绿地、摩尔线程、海控完整，中际旭创第 11 页跨页校验失败，双评分留空。海控前一日补历史第 3 页校验失败。未导入隔离数据。
动态分页 v2 已验证，7 项相关测试通过。按用户要求手动增量一次，90 次请求、0 重试。中际旭创 24 页去重 2 条后发布 407 条。海控回溯第 50 页达到可见上限，12 月 17 日不完整。8765 页面实测 12 月 29 日手动榜单 8 行，中位数分 21.3、平均值分 22.5。

### 2026-12-30 帖子存储优化

068 已在本机 8765 自动备份后迁移。对照备份逐条解码 5710 条修订及 55 天完整分析，结果一致。含索引、指纹字典的实际页占用 1352 → 952 KiB，减少 29.6%。未执行 VACUUM。页面 HTTP 200，海控中位数分 21.34、平均值分 22.53。分组历史可见上限和分页缺口保留。

雪球与维护定向测试 21 项通过。隔离内存库按股票、帖子及修订排序装载 3784 行，21 轮中位数，完整分析 6.698 → 5.938 ms，新增 1000 行（含查重及回滚，不含磁盘提交）3.448 → 4.306 ms。模拟 77400 行，7 轮完整分析 96.169 → 69.119 ms。排序装载约节省 50%，日常库以实际页占用为准。统计见 data/verification/reports/xueqiu-preflight/compact.json 及 compact-scale.json。

### 2026-12-30 单股请求失败隔离与补采

普通请求错误按股票记录，切换批次时等待传输锁、清除局部错误；拒绝、恢复验证失败、登录、取消及未分类异常保留。离线跨股 HTTP 400/503、停止条件、分段、错误响应分类等 15 项定向测试通过。8765 首次两股各自首屏 HTTP 400，确认第二股有独立来源。新增内存识别后间隔超过五分钟再次增量，批次 12302、12303 共 116 次请求，均为 HTTP 200。宁德时代新增 503 条，完整 12/25–12/29，金龙鱼新增 899 条，完整 5/17–12/29。两股第 50 页达到可见上限，边界残日不发布。Edge 只读验收趋势 5、227 个点。排名沿用同日最后一次任务的两股范围。
