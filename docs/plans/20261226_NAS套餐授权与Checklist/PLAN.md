# NAS 套餐授权与 Checklist

Windows 使用现有 ChatGPT OAuth 客户端完成回环授权。独立授权工具通过标准输入调用 NAS 导入命令，群晖传输走 SSH。Linux 凭据文件位于 `instance/ai-private` 的独立挂载，由应用组装注入现有分析服务。复用实例锁，导入时服务须处于停止状态。

NAS 启动策略与 HTTP 门禁按开关开放 Checklist 和经营判断的创建、取消及模型配置，复用登录和同源校验。研究路由接入现有经营判断服务，复用同一 OAuth、模型偏好、队列和 SQLite 历史与恢复。NAS 经营判断使用既有两阶段模型流程和来源验证，客户端生成按钮沿用现有组件。应用直接访问 Alphaliner 的既有单股补充来源仍仅用于桌面端，NAS 依靠联网检索获取行业证据。联网财报准备维持既有开放范围。

验证凭据导入、权限、重启加载、刷新、路由门禁和 Checklist 入库。经营判断新增验证包含两阶段模型、来源绑定和各自历史、模型关闭时历史可查、跨站与未授权拒绝。先做隔离测试，再用本地 Docker 验证服务。真实套餐验收需要用户授权并明确生成。

Checklist 财报准备：NAS 同时开启采集和模型后，`nas_access.py` 允许已登录、同源的单股 `/api/analysis/prepare` 请求。`routes/research.py` 提供按钮能力，并委派给现有 `CompanyReportService`。NAS 来源适配器使用公共 `cninfo` 预算和证据，复用既有公告筛选、PDF 校验与缓存。桌面沿用原传输，运行互斥沿用财报服务现有锁。核对按钮能力、门禁、首次准备、刷新、证据与拒绝冷却。

财报准备代理超时修正：生产和演练 Nginx 配置将 `/api/analysis/prepare` 纳入现有长操作规则，Checklist 前端保留 JSON 业务错误并为非 JSON 错误显示 HTTP 状态。使用延时响应核对该操作和普通路径的代理行为。
