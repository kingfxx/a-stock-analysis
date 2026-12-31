# NAS 部署目录

| 需要做什么 | 仓库入口 |
|---|---|
| 更新或安全重启现有群晖实例 | [群晖更新手册](UPDATE.md) · [更新器入口](update.sh) |
| 找正式群晖的部署模板 | [Compose 和雪球覆盖配置](synology/) · [Nginx 配置](synology/nginx.synology.conf) |
| 构建应用镜像 | [Dockerfile 和依赖清单](image/) · [构建命令](docs/DEPLOY.md#构建) |
| 启动本机隔离验收 | [验收模板与脚本](test/) · [部署和验收手册](docs/DEPLOY.md) |
| 找发布、恢复、迁移或授权工具 | [CLI 工具](tools/) |
| 查验收记录或既有安装包 | [部署状态](docs/STATUS.md) · [升级审查](docs/upgrade-review.txt) · [历史安装包](artifacts/) |

`synology/` 保存仓库模板。现有群晖实例继续使用其部署目录下的 `compose.yaml`、`.env` 及 `NAS_NGINX_CONFIG` 挂载。仓库内忽略的 `production/` 和 `.env.local` 是本机资料。
