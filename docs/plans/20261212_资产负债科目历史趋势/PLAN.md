# 资产负债科目历史趋势
沿用 GET /api/statements → domains/financials/statements.py 的本地报表，复用 items、extract，给主图科目附上截至所选报告期的余额及变动。financial-statements.js 管理弹窗及筛选，复用 plot 和主题，样式归同名 CSS，index.html 更新资源版本。无新路由、采集、存储或常驻状态。同步财务分析文档。
隔离测试覆盖基期、缺失、零值和来源。浏览器验证真实点击、筛选、关闭、主题与现金流切换。
补充历史弹窗外部点击关闭，在浏览器验证内外点击边界。
修复历史图深色悬浮透底。验证两种主题在固定资产同一日期的提示。
