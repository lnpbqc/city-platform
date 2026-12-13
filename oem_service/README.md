# OEM 双模型独立服务

部署按运行平台选择一份完整手册，OEM 安装、启动和更新均已写在其中：

| 平台 | 完整手册 |
| --- | --- |
| Windows | [Windows 部署](../docs/windows部署说明.md) |
| Linux systemd | [systemd 部署](../docs/Linux-systemd部署.md) |
| Linux Docker／非 systemd | [非 systemd 部署](../docs/Linux非systemd部署.md) |

服务使用独立 Python 3.11 环境，默认端口 18745。模型来源、权重校验值和预处理见 [OEM 调研](../docs/OEM轻量模型调研.md)。

模型文件按名称分目录存放，公共清单记录相对于 `models` 的文件路径：

```text
models/
├── manifest.json
├── fasterseg/
│   ├── arch_1.pt
│   └── weights1.pt
└── sparsemask/
    ├── mask_thres_0.001.npy
    └── checkpoint_63750.pth.tar
```

`OEM_MODEL_DIR`、下载脚本的 `--destination` 和冒烟脚本的 `--models` 均指向公共根目录。新下载按模型分目录；服务同时兼容旧版根目录的 FasterSeg 文件，无需手动移动已有权重。

在 `oem_service` 目录安装依赖、设置设备后，准备两种模型并启动：

```bash
uv run --no-sync python scripts/download_models.py --model all
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 18745
```

`GET /v1/models` 返回各模型可用状态；`POST /v1/jobs` 的 `model_id` 可选 `fasterseg`、`sparsemask`，省略时使用 FasterSeg。作业及结果清单绑定模型版本。同一队列串行执行，按需加载一个模型；某模型缺失或加载失败不自动切换。

健康检查除 `ready/device` 外返回 `job_purge:true`。`DELETE /v1/jobs/{id}` 只取消；主平台删除任务或批次时使用 `?purge=true` 清理远端文件。运行中的作业先停止，释放文件后清理；未完成清理可由主平台重试。此次任务、资产管理改动需同时更新主平台、数据库和推理服务。

`worker_alive` 表示队列存活，`storage_ready` 表示存储写入正常，两者与模型可用状态共同决定 `ready`。元数据写入失败后暂停状态提交并重试；恢复后继续处理，不重复执行已完成的推理。队列或存储不可用时，新提交返回 503。主平台保留全部重试关联，删除任务、批次及舍弃结果会清理对应各次远端数据。

Windows 启停命令保持不变。`start.ps1` 核对进程创建时间、当前环境解释器和服务目录，兼容旧数字 PID 记录；归属不匹配时提示错误并保留进程。
