# 后端代码导航

从仓库根目录执行 `python app.py --port 8765 --open-browser`。主包为 `stock_analysis`，不再提供旧 `quarterly_dashboard` 导入路径。

| 目录／文件 | 职责 |
|---|---|
| `paths.py` | 稳定的项目、数据与前端根路径 |
| `infrastructure/runtime_settings.py` | 桌面默认模式与 NAS 隔离策略。镜像入口和挂载校验见 [NAS 目录与部署](../deploy/nas/README.md)，不改变 AppSettings 的路径字段 |
| `runtime.py` | HTTP 服务、唯一调度器、退出与恢复重载生命周期 |
| `infrastructure/startup_timing.py` | Windows 托盘和 NAS 初始化线程的分段计时，进入服务循环前结束。日志查看方式见 [更新说明](../deploy/nas/UPDATE.md)。 |
| `infrastructure/startup_state.py` | 实例锁内的单次正常退出凭据与数据库文件身份核对 |
| `runtime_control.py` | 可选桌面生命周期控制：事件循环就绪、恢复换绑、关闭准入后检查活动与安全退出；不导入 UI |
| `container_control.py` | NAS 复用 RuntimeControl 和 RequestGate，处理发布冻结、就绪检查、停机取消和等待。信号与容器内 Unix 套接字适配在 deploy/nas/tools |
| `deploy/nas/tools/migration.py` | 一次性离线快照、证据哈希和卷暂存。复用 SQLite 备份及正式财报清单，容器只在通过校验后登记新卷。 |
| `deploy/nas/tools/maintenance.py` | 宿主 NAS 发布、备份及隔离恢复。Compose 调用单独封装，维护标记跨容器重启生效，放行意图入日志后禁止自动回退。 |
| `deploy/nas/tools/synology.py` | DSM 升级事务和放行日志。synology_docker 适配宿主 Compose，release_state 持久化记录，安装见 [群晖更新](../deploy/nas/UPDATE.md)。 |
| `maintenance/nas_upgrade.py` | 容器内迁移历史预检、持锁复核及迁移前 SQLite 备份登记。普通候选不制作升级快照。 |
| `desktop/` | 可选 Windows 托盘、命名互斥量/激活事件及轮转日志；通过 runtime 控制后台，与 HTTP 共用一个进程 |
| `desktop/restart.py` | 托盘重启的完整进程交接：同环境 pythonw 启动、等待原进程退出，保留端口且不重复打开浏览器；不导入业务模块 |
| `maintenance/database_checks.py` | 手动只读校验任务、门禁活动登记及最近一次摘要 |
| `maintenance/runtime_activity.py` | 退出前检查持久化采集、同步、分析状态；NAS 发布复查备份与子进程锁，宿主停机按原采集状态请求取消 |
| `infrastructure/idle_cache.py` | 有界缓存的逐条单调时钟访问记录及一小时空闲释放，复用各领域原锁；应用回收回调由唯一 Scheduler 的30秒循环调用，不另建线程 |
| `infrastructure/memory_reclaim.py` | 无前台请求一小时且无任务时，每小时GC及Windows未使用LFH堆页回收，记录前后真实内存；复用原请求/恢复门禁，不压活跃工作集；runtime拥有实例 |
| `application.py` | 唯一数据服务、行业/AI/维护实例组装，以及初始化和恢复清理 |
| `http/` | server 保留协议/鉴权/门禁，routes 按功能分发；rendering 负责侧栏、页面模板与安全插值 |
| `http/nas_access.py` · `http/routes/auth.py` | NAS 专用 Unix 上游、可信 HTTPS Origin 与 Cookie 准入；登录、会话页及注销 |
| `http/routes/maintenance.py` · `maintenance/database_restore.py` | NAS 管理员数据库维护和恢复使用既有预览、请求门禁与重载；备份文件独立流式上传，替换库时保留本机来源预算与冷却 |
| `http/routes/research.py` · `domains/research/reports/nas_report_source.py` | NAS Checklist 财报准备能力与显式请求分发；巨潮目录及 PDF 通过公共 `cninfo` 预算和原文归档，财报筛选与解析复用 `CompanyReportService` |
| `infrastructure/nas_auth.py` | 独立卷的本地管理员凭据、登录限速和进程内多设备会话，恢复重绑时统一撤销 |
| `infrastructure/` | SQLite 连接、事务、版本检查及网络基础；SQL 历史在 `migrations/` |
| `collection/` | 公共运行控制、来源归档、预算、锁、限速、调度及已注册任务适配；publication_counts提供不含IO的发布计数，collection_progress只读汇总公共批次 |
| `maintenance/` | 统计、备份恢复、空间整理和清理 |
| `domains/stocks/` | 股票库、行情、公告、分红、筹码；data_service 负责个股加载和数据组装，source_parsers 负责离线解析，sync_support 提供共享同步状态与策略 |
| `domains/stocks/stock_lookup.py` | 顶部名称／代码只读查询，名称来自本地股票库和最新申万成员，完整名称优先，返回明确候选 |
| `domains/etfs/` | 场内 ETF 采集范围、行情交接、分红核对和事实发布。来源适配通过公共 RequestCollector，解析与存储独立 |
| `domains/stocks/stock_search.py` / `stock_search_worker.py` | 股票全拼及首字母预生成；初始化批量补缺，名称写入同事务发布，pypinyin 仅在短命离线子进程加载；股票库读取只读持久字段 |
| `domains/stocks/collection_operations.py` | 个股首次、手动和分组任务的范围、原子领取、执行及失联收尾，复用事实服务及公共来源 |
| `domains/stocks/collection_process.py` / `collection_worker.py` | 主后台派发和回收短命子进程，子端绑定现有数据库并执行单个个股任务。进度、取消和结果继续通过 SQLite 共享 |
| `infrastructure/process_coordination.py` | 采集子树的 Windows 生命周期管理及同库进程锁，服务启动、恢复换库和自动备份复用 |
| `domains/stocks/group_execution.py` | 分组业务依赖及有界工作线程，复用唯一operation和取消生命周期 |
| `domains/stocks/group_requests.py` | 独立来源通道、最多20股请求合并及全页校验/内存分流，同源仍走公共collector |
| `domains/stocks/group_batches.py` | 真实共享分段合并、逐股同事务计数和批次终态，不复制source |
| `domains/stocks/collection_schedules.py` | 分组规则/公共槽位适配、固定范围及管理页摘要；由唯一公共Scheduler调用 |
| `domains/stocks/identity.py`、`hk_collection.py`、`hk_dashboard.py` | 共享证券身份、港股采集工作委派及三页本地数据组装；采集沿用 `stocks` 公共操作 |
| `domains/financials/hk_statement_service.py`、`hk_segments.py` | 东财港股财务和年度主营收入来源适配；解析与共享事实发布分别由纯解析模块和存储函数承担 |
| `collection/collection_schedule.py` | 纯北京时间日历计算，包含日检查日期与财报季截止日前后窗口；不请求或读写数据库 |
| `collection/schedules.py` | 各模块多日程身份、合并配置及软删除；执行槽位仍由唯一Scheduler管理 |
| `collection/source_archive.py` / `source_archive_read.py` | 公共响应按月分卷、校验、清理与单文件恢复；透明读取和旧快照清单回退 |
| `collection/source_archive_service.py` | 本地归档手动操作及月度计划，复用后台生命周期、计划槽位和维护门禁 |
| `collection/schedule_overview.py` | 按独立规则只读关联最近5次手动与定时运行，复用公共计数；日程启停校验及开关更新，不执行采集 |
| `collection/schema_upgrade.py` | v44控制元数据事务迁移、历史诊断归属及旧表退役，不联网 |
| `domains/stocks/collection_plan.py` | 个股真实来源分段规划与失败恢复选择，不创建独立item层 |
| `collection/execution_context.py` | 组合采集执行中的父任务元数据与取消回调，作用域退出自动恢复 |
| `domains/financials/` | 财务周期、报表、指标与主营构成；payloads 组装财务视图数据 |
| `domains/valuation/` | 估值、DCF、股息预测；纯计算在 calculations，视图数据组装在 payloads |
| `domains/valuation/local_reference.py` | 持仓与组内估值共享证券本地参考读取、事实版本校验及有界缓存 |
| `domains/stocks/group_valuation.py` | 在一致的只读快照中解析可见组成员并投影估值摘要 |
| `domains/valuation/institution_forecast_parser.py` | 标准库 HTML 表格纯解析与机构净利润预测校验，无 pandas、网络或存储依赖；请求仍由 institution_forecast 复用公共采集 |
| `domains/indices/` | 指数定义、采集、查询、行情与编码 |
| `domains/indices/index_repository.py` · `index_read_service.py` | 当前目录、单指数覆盖及股债利差候选查询，分类型合并并发读取和有界缓存。大盘拥挤度紧凑响应由 `domains/market/market_congestion.py` 组装。 |
| `domains/indices/sina_index_collection.py` · `sina_index_parser.py` | 创业板50新浪日线采集与历史文件、收盘快照解析 |
| `domains/market/trading_calendar.py` | 当前沪深交易日历逐日存储，ETF 和指数可读，首次从公共归档准备，新响应由既有指数采集入口获取。固定新浪解码资源由市场领域管理。 |
| `domains/industries/` | 通用行业分类、成员、财务／市值汇总与比较；company_preview.py 只读组装单公司快览，company_snapshot.py 读取最新市值、源估值和对比基准 |
| `domains/financials/company_preview_metrics.py` | 行业公司快览纯周期、同比及派生计算；不引入网络或存储 |
| `domains/financials/company_preview_dividends.py` | 快览上年分红方案纯解析、保守年度合并及季末股息率估算，不取数、不写库 |
| `domains/market/` | 全市场财务、交易快照、拥挤度、国债及市场数据工具；market_financial_missing.py负责按公司／接口缺行的手动补缺，不修改既有行 |
| `domains/notes/` | 投资笔记与数据快照 |
| `domains/portfolio/` | 券商快照与流水、来源留存、快照对账、重估及盈亏复算 |
| `domains/portfolio/company_analysis_read.py` | 只读组装所选持仓、交易账本及公司经营序列 |
| `domains/portfolio/company_history.py`、`company_metrics.py` | 按自然日加权股数和成本、折算财务指标与同比贡献 |
| `domains/financials/portfolio_facts.py` | 持仓公司本地财报、股本及分红事实读取 |
| `domains/portfolio/reference.py` | 本地证券行情与估值引用，指定宽基 ETF 引用跟踪指数估值。按证券和截止日缓存，引用数据变更后失效，闲置一小时由既有调度器回收 |
| `domains/portfolio/performance_read.py` | 由 performance_revision.py 仅缓存合并账户全部证券的结果，其他组合按需复算。performance_read.py 从本地快照、账本和行情复算盈亏，按当前账户和证券组合组装收益率输入，通过指数域读取基准日收盘点位 |
| `domains/portfolio/revaluation.py` | 按实际行情日计算、保存和删除本地持仓版本。与港股盈亏共用 hk_calendar.py，2026 年港股休市按前一交易日未复权收盘估值 |
| `domains/portfolio/holdings_projection.py` / `projected_snapshot.py` | 按账本推算当前或指定收盘日的持仓数量、成本、现金及市值 |
| `domains/portfolio/manual_fields.py` / `manual_entries.py` / `ledger_storage.py` | 手工录入的字段与业务归一、本地候选和事务编排、手录及文件导入共用的账本保存与归档 |
| `domains/portfolio/activity_read.py` | 历史成交及银证转账的北京时间范围、列筛选、排序和分页 |
| `domains/portfolio/cash_history.py` | 以确认的券商期末现金及实际流水倒推余额，并计算含现金的资产估算 |
| `domains/portfolio/hk_performance.py` | 以券商快照汇率及未复权日线估算招商 01919 人民币市值，按实际入账日复算已确认股息 |
| `domains/portfolio/history_collection.py` / `history_source.py` / `history_prices.py` | 清仓窗口的手动补采与分段发布、腾讯分页证据适配、区间行情及出处查询 |
| `domains/research/` | 研究报告、Checklist、经营判断、模型适配及行业专题 |

行业专题放在 `domains/research/sectors/<行业>/`，航运已归入 `shipping/`。领域专属采集、计算和存储在主题内组织，跨主题的预算、归档和请求锁复用公共采集层。

`domains/research/sectors/aluminum/` 负责 601600 和 000807 的周期盈利预测、独立财务与敞口参数、共享行情和按股票保存的不可改写快照。参见 [铝业周期盈利分析](../docs/aluminum-forecast.md)。

纯计算函数不主动取数或写库。已有 `valuation.py` 与 `update_service.py` 保留原函数导出供现有调用者使用；新增调用优先直接引用 `calculations.py` 或 `sync_support.py`。

`sources.py` 保留请求、分页和跨响应复权验证；纯解析实现位于 `source_parsers.py`，原解析导出仍兼容。数据服务显式接收 `infrastructure/app_settings.py` 的路径配置，领域模块不依赖 HTTP。

SQL、提示词、JS 解码器、字段定义、证书和 OCR 脚本为业务资产，位置跟随所属模块；不能仅按 Python 文件迁移。项目数据、来源响应、PDF、笔记和凭据仍在原配置位置。生成缓存不提交。

迁移阶段、完整文件映射和已知测试基线见 [计划](../docs/plans/done/20261025_代码目录结构整理/PLAN.md) 与 [验收](../docs/plans/done/20261025_代码目录结构整理/ACCEPTANCE.md)。

HTTP 与来源职责进一步拆分见 [本轮映射](../docs/plans/done/20261026_HTTP与来源职责拆分/MIGRATION_MAP.md) 与 [验收](../docs/plans/done/20261026_HTTP与来源职责拆分/ACCEPTANCE.md)。

### 日频采集
collection/daily_process.py 登记三个独立任务及子进程生命周期，collection/daily_worker.py 负责领取、交易日范围、取消和分段执行。domains/etfs/daily_sources.py 负责清单与份额来源，daily_parsers.py 和 daily_storage.py 分别负责解析和事实修订。股票日频沿用 domains/market/market_trade_snapshot.py。日历和采集配置仍归各自原模块。

domains/indices/calendar_refresh.py 负责交易日历增量检查窗口判断，复用指数新浪日历下载及市场日历发布，由统一管理中的 trading_calendar 日历日任务触发。

指数分析的「主动 ETF 持仓追踪」由 http/routes/indices.py 传入采集名单，domains/etfs/holdings_reader.py 按交易日历只读清单、前交易日份额与本地收盘快照，按清单日从 industries/portfolio_lookup.py 读取申万行业路径。近 1、10 或 30 个交易日的增减持榜按每只 ETF 在所选区间内最早和最晚的有效快照计算，页面展示可比基金覆盖及明细中的实际对比日期。默认使用不晚于清单日的最近收盘价，盘前口径截至上一交易日；缺清单日涨跌幅留空，holdings.py 计算估算持仓及变化拆分。全部持仓展开行点击趋势才调用 /api/indices/active-etfs/trend，通过交易日、证券及清单索引查询单股，复用 positions 汇总所选清单日截至近 30、60 或 90 个交易日的可估算持股。前端位于 web/features/indices/active-etfs.js 和同名样式表。

增减持榜的市值净变化以净变动股数乘各股最新可用未复权收盘价估算。读取层在腾讯未复权日线及全市场收盘快照中选较新交易日，同日优先腾讯，金额悬浮提示标明实际价格和日期。
domains/etfs/active_funds.py 维护主动 ETF 代码及简称，供采集名单和持仓穿透共用。基金规模与个股明细来自同一份本地快照。

## 雪球热度

domains/xueqiu 下 account 管 NAS 登录会话与子进程，profile_guard 管挂载、互斥和密钥版本，login_worker 管官方页面交互与重新验证，login_landing 将入口导航接入公共请求预算。operations 管范围，worker 和 pipeline 编排，browser 统一持久化浏览器启动参数并管理采集会话，source 管页面响应与分页，parser 和 metrics 纯计算，storage 与 read 管事实和查询，codec 管帖子编码，schema_upgrade 迁移旧版事实。详见[雪球热度](../docs/xueqiu-heat.md)。

雪球逐帖分类由 sentiment_parser 清洗输入和校验模型输出，sentiment_storage 管理版本、批次及临时输入，sentiment 在应用内复用研究模型连接，sentiment_read 查询结果与覆盖。采集子进程只发布已验证窗口及临时输入。
