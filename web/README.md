# 前端资源导航

| 目录 | 内容 |
|---|---|
| `pages/` | HTML 页面入口 |
| `shared/` | 公共侧栏、选股、日期处理和布局 |
| `shared/mobile-bootstrap.js`、`mobile.css`、`mobile.js` | 手机设备判断、独立布局、导航和触控。原有页面操作与取数仍归对应功能模块 |
| `features/` | 按财务、估值、指数、行业、市场、笔记、研究和维护功能组织的 JS／CSS |
| `features/research/sectors/shipping/` | 航运研究前端 |
| `features/portfolio/` | 持仓分析页面、券商文件预览和历史成交 |
| `features/portfolio/company-analysis.js` | 持仓公司筛选、权益折算趋势、资金及成本比较、流水核对 |
| `vendor/` | 第三方资源及原许可证说明 |
| `samples/` | 现有示例资源 |

磁盘路径与浏览器 URL 分开。例如 `/dcf.js` 仍指向 `features/valuation/dcf.js`，`/indices` 仍由后端加载 `pages/indices.html`。

`asset-map.json` 显式记录原逻辑资源名到磁盘位置，Python 通过 `stock_analysis.http.assets.asset_path()` 读取。新增对外资源时同时更新映射及后端相应 HTTP 白名单；放进目录或加入映射不会自动公开文件。HTML 页面中的 API、资源 URL 与 DOM 契约保持现有行为。

研究页面内联手机设备判断。只有手机浏览器或投资研究 APK 请求手机样式和脚本。电脑窄窗口继续使用原有断点。APK 的构建和安装见 [Android 客户端](../android/README.md)。
