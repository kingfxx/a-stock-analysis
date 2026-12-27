# 行业内对比读取提速

估值入口经 industry.js 调用 GET /api/industry，http/routes/industries.py 交给 application 复用的 IndustryService。仅在 domains/industries/industry_service.py 调整 _load_cached 的旧季度市值选版与 read 的行业分组。来源、财务计算、缓存与锁仍由现有模块管理，不增状态、表或接口。

以中远海控三级 TTM 为基准，检查旧版回退、快照优先、多级分组及冷暖缓存。通过隔离测试后安全重启 8765，核对日志与首次和连续请求。NAS 按实际发布版本分开记录。

## 跨页面行业入口

指数行业详细、指数和持仓侧栏都通过 /?tab=industry 进入主页。http/routes/pages.py 识别显式直达，http/rendering.py 复用主页模板和转义，stocks/data_service.py 只组装个股上下文和股票库。index.html 沿用行业和导航组件，离开轻量页时按目标加载完整页。保留刷新及普通首页流程。验证一级、二级、侧栏、返回个股和 NAS 会话链接，测量 8765 页面与接口后推送镜像。
