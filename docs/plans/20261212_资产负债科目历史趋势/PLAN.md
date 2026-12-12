# 资产负债科目历史趋势
沿用 GET /api/statements → domains/financials/statements.py 的本地报表，复用 items、extract，给主图科目附上截至所选报告期的余额及变动。financial-statements.js 管理弹窗及筛选，复用 plot 和主题，样式归同名 CSS，index.html 更新资源版本。无新路由、采集、存储或常驻状态。同步财务分析文档。
隔离测试覆盖基期、缺失、零值和来源。浏览器验证真实点击、筛选、关闭、主题与现金流切换。
补充历史弹窗外部点击关闭，在浏览器验证内外点击边界。
修复历史图深色悬浮透底。验证两种主题在固定资产同一日期的提示。
扩展利润表主瀑布图。statements.py 抽取利润瀑布行构造，沿用 metric 生成各期累计和单季。financial-statements.js 共享历史弹窗，独立口径，保留现金流点击。验证净额、成本符号、缺期、浏览器三表切换及实点。
扩展现金流明细区。复用 statements.py 的 metric 和历史取数循环，financial-statements.js 在明细与三类净额同图之间切换，沿用历史筛选。测试默认明细、切换、单季度金额与实际页面。
在 net_history 同步计算期末减期初，历史图叠加总净现金流折线。验证累计、单季和缺数。
现金流历史加入 CAPEX 和自由现金流，复用主表公式，验证累计、单季、金融企业和图例显隐。
