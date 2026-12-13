# 建筑轮廓与高度服务

选择一份平台手册即可完成安装、配置、启停和更新。

| 平台 | 完整手册 |
| --- | --- |
| Windows | [Windows 部署与更新](../docs/windows部署说明.md) |
| Linux systemd | [systemd 部署](../docs/Linux-systemd部署.md) |
| Linux 容器或非 systemd | [Supervisor 部署](../docs/Linux非systemd部署.md) |

服务使用独立的 Python 3.11 环境，默认监听 `127.0.0.1:18746`。Pix2Poly WHU 提取建筑轮廓，RS3DAda 估算离地高度。模型目录只需两个文件。

```text
models/
├── pix2poly-whu-epoch_499.pth
└── RS3DAda_vitl_DPT_height.pth
```

DINOv2 是 RS3DAda 的特征提取网络，参数已包含在第二份权重中。服务自带[推理代码和许可](vendor/UPSTREAM.md)。`BUILDING_MODEL_DIR` 和 `BUILDING_STORAGE` 的相对路径都以 `building_service/` 为基准。

## 任务接口

`GET /health` 返回 `ready`、实际设备 `device` 和加载错误 `error`。设置 `BUILDING_TOKEN` 后，任务请求需携带 `Authorization: Bearer <token>`。

| 接口 | 用途 |
| --- | --- |
| `POST /v1/jobs` | 用 `image` 上传带坐标的 8 位 RGB 或 RGBA GeoTIFF，有效区域不超过 4096 × 4096 像素。可同时上传 `footprints` 轮廓文件 |
| `GET /v1/jobs/{id}` | 查看状态与失败原因 |
| `DELETE /v1/jobs/{id}` | 取消排队中或运行中的任务。传入 `purge=true` 可清理已结束的任务及文件 |
| `GET /v1/jobs/{id}/artifacts` | 下载成功任务的 WGS84 GeoJSON |

省略 `footprints` 时由 Pix2Poly 提取轮廓。提供 WGS84 GeoJSON FeatureCollection 时，服务跳过轮廓提取，按每个 Polygon 或 MultiPolygon 要素分别估高。输出保留原几何、要素 ID 和业务属性，更新模型字段，将 `footprint_model` 标为 `provided` 并移除白模显示字段 `map_extrude_height_m`。部分覆盖时只采样有影像的区域，无重叠像素的要素跳过。

同一影像和同一轮廓输入使用相同的 `Idempotency-Key` 会复用任务，失败后用新键重试。服务取每栋楼范围内有效像素的高度中位数，写入 `model_height_estimate_m`。发布时为有效估高写入地图拉伸字段。点选建筑可查看以米为单位的模型估高。[模型对比与适用范围](../docs/建筑建模模型对比.md)

大图按原始分辨率分块推理。估高窗口重叠区域取平均后，再为每栋建筑取高度中位数。原始影像总面积仍限 6400 万像素。

## 开发测试

在项目根目录运行，设备选项与本机部署一致。以下为 CPU 示例。

```bash
uv sync --project building_service --locked --extra cpu
uv run --no-sync --project building_service python -m unittest discover -s building_service/tests -v
```
