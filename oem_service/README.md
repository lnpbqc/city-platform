# OEM FasterSeg 独立服务

部署按运行平台选择一份完整手册，OEM 安装、启动和更新均已写在其中：

| 平台 | 完整手册 |
| --- | --- |
| Windows | [Windows 部署](../docs/部署说明.md) |
| Linux systemd | [systemd 部署](../docs/Linux-systemd部署.md) |
| Linux Docker／非 systemd | [非 systemd 部署](../docs/Linux非systemd部署.md) |

服务使用独立 Python 3.11 环境，默认端口 18745。模型来源、权重校验值和预处理见 [OEM 调研](../docs/OEM轻量模型调研.md)。

健康检查除 `ready/device` 外返回 `job_purge:true`。`DELETE /v1/jobs/{id}` 只取消；主平台删除任务或批次时使用 `?purge=true` 清理远端文件。运行中的作业先停止，释放文件后清理；未完成清理可由主平台重试。此次任务、资产管理改动需同时更新主平台、数据库和推理服务。
