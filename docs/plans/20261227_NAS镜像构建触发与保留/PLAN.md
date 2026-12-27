# NAS 镜像构建触发与保留

- `.github/workflows/nas-image.yml` 调用 `deploy/nas/tools/release.py` 判定普通 main 推送是否包含镜像输入更新。基于 Dockerfile 专用忽略文件，复用同一判定检查 nas-stable 候选是否过期。手动构建和正式标签继续沿用已有目标检查。
- `deploy/nas/tools/ghcr.py` 持有 GHCR 发布及版本清理职责。工作流成功发布并上传制品后清理。所有写包任务使用同一个 Actions 并发组。
- 使用临时 Git 库验证路径判定，使用模拟 GHCR 响应验证分页、保留和删除前复查。运行现有 NAS 发布专项测试并检查工作流。此变更只涉及 CI 与发布工具。
