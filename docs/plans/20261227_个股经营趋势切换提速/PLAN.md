# 个股经营趋势切换提速
P0 由 stocks/dashboard.py 复用 StockDataService 与 shared_reader，在同一只读快照取数后计算，去掉重复计算及选股器离页写入。估值领域复用每日股息率。
P1 首页路由对已有 A 股趋势页先给财务，stocks 路由只读补齐估值和筹码。页面核对代码和快照，手动刷新优先。保留港股、旧缓存、初始化和采集中的原有行为。
P2 StockDataService 持有 dashboard_cache，复用 IdleCache、应用回收调度和锁。HTTP 层协商 gzip。隔离用例、原库只读等价检查、8765 安全重启并测四股切换。

补充 NAS 关闭日程时的回收路径。在 runtime 的服务循环中仅触发空闲回收，沿用门禁并验证冻结与停机。
