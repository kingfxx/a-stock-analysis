# 决策

- 保留 `production/`、`.env.local` 和群晖实际部署路径。仓库中的模板整理独立于已部署的挂载和更新事务。
- 发布包继续使用原有的 `update.sh`、Compose 文件名、`tools/` 和 `test/xueqiu-seccomp.json` 安装布局。镜像内依赖清单和入口路径沿用原约定。
- 工作区此前已有 Checklist 超时修复。移动 Nginx 模板时保留该修复，前端和演练代理的既有改动继续留在工作区。
