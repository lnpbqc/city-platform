# OEM 轻量模型接入调研

核查日期：2026-11-26。来源为上游源码和官方文档；尚未运行模型的事项另行记录。

## 模型与输入输出

- 仓库是 SparseMask/FasterSeg 的研究演示，所谓 api 目录为模型实现，不是 HTTP 接口。接入需要自己封装服务。[README](https://github.com/cliffbb/oem-lightweight)、[模型](https://github.com/cliffbb/oem-lightweight/blob/main/oem_lightweight/model.py)
- 原始标签 1–8 对应裸地、草灌地、开发用地、道路、树木、水体、农业用地、建筑；模型内部为 0–7，原始 0 转为忽略标签 255。[配置](https://github.com/cliffbb/oem-lightweight/blob/main/config.py)、[编码](https://github.com/cliffbb/oem-lightweight/blob/main/oem_lightweight/utils.py)
- 演示将整幅图拉伸到 1024×1024。OpenCV 读取 BGR，FasterSeg 再转 RGB；ToTensor 后使用 mean=[0.4325,0.4483,0.3879]、std=[0.0195,0.0169,0.0179]。默认原图加水平翻转 TTA。[读取](https://github.com/cliffbb/oem-lightweight/blob/main/oem_lightweight/utils.py)、[推理](https://github.com/cliffbb/oem-lightweight/blob/main/oem_lightweight/evaluator.py)
- 上游保存 PNG，不保留 CRS、仿射变换，也没有 GeoJSON 或完整滑窗拼接。工程实现必须单独处理地理配准与大图推理。[入口](https://github.com/cliffbb/oem-lightweight/blob/main/eval_oem_lightweight.py)

## 类别颜色（沿用仓库，不混用官网新配色）

| ID | 名称 | HEX |
| --- | --- | --- |
| 1 | 裸地 | #800000 |
| 2 | 草灌地 | #00FF00 |
| 3 | 开发用地 | #C0C0C0 |
| 4 | 道路 | #FFFFFF |
| 5 | 树木 | #318B57 |
| 6 | 水体 | #0000FF |
| 7 | 农业用地 | #7FFF00 |
| 8 | 建筑 | #FF0000 |

来源：[config.py](https://github.com/cliffbb/oem-lightweight/blob/main/config.py)。颜色用于显示，不能通过彩色图反推类别作为正式成果。

## 环境与前置验证

- 上游依赖未锁版本；notebook 元数据为 Python 3.8.13。模型有 CPU/CUDA 路径，但吞吐量未验证。[依赖](https://github.com/cliffbb/oem-lightweight/blob/main/requirements.txt)、[推理](https://github.com/cliffbb/oem-lightweight/blob/main/oem_lightweight/evaluator.py)
- config.py 按固定目录名 OEM-LightweightModel 推导路径，不能原样用于独立服务。[配置](https://github.com/cliffbb/oem-lightweight/blob/main/config.py)
- FasterSeg 需要单独取得 arch_1.pt、weights1.pt。README 提供 Google Drive 链接，规划阶段没有验证下载和可加载性。[权重入口](https://github.com/cliffbb/oem-lightweight#lightweight-model)
- 源码为 MIT，需保留许可；权重下载与模型加载列为实施第一道门槛。[许可](https://github.com/cliffbb/oem-lightweight/blob/main/LICENSE)
- 官方训练数据的地面采样距离为 0.25–0.5m。底图输入尺度与影像来源会影响效果，不能把训练数据描述当成平台实测准确率。[官方介绍](https://open-earth-map.org/overview.html)

## 地图接入

Cesium ImageryProvider 提供 requestImage、tilingScheme、tileWidth/Height 和层级范围，可据当前纯影像 provider 提取切片；实际源的可读性仍须逐一验证。[Cesium 文档](https://cesium.com/learn/cesiumjs/ref-doc/ImageryProvider.html)

工程决策：输入与分类结果保留像素定位，存栅格原件，再矢量化接入现有数据资产。仅保存彩色截图无法支撑分类面查询、准确回贴和增量覆盖。

## 实际验证记录

- 2026-11-26：开始核验源代码、权重获取和本机独立环境。结果将在实际执行后补录。

### 实施验证结果

FasterSeg 架构与权重均已下载，通过 SHA-256 核验。上游提交固定为 8b301688b870f0eb8a5b93337ca3bc90a28734c4，架构校验值为 8e8a78306fb6e9852a11f504ea13511e6c94611dc174f8e3c8c5d49580a444bd，权重校验值为 7fc946103594e37da51cb8be87623acb0875059c979730564c5ea7da13507b39。

独立环境采用 Python 3.11、PyTorch 2.7.1 CPU 构建，完整依赖锁定在 oem_service/uv.lock。旧架构文件包含 NumPy 标量，使用受限安全类型白名单加载，没有关闭 weights_only。滑窗融合平均原始类别分数；单切片的 exp 为单调变换，省略该步不改变类别选择，并避免溢出。

913×777 的上游真实卫星影像裁剪已完成无真值推理，输出尺寸一致，NoData 228 像素保持零，其他有效像素分类 ID 均在 1–8。记录见 output/oem-smoke/cpu.json。

真实模型跨进程流程已跑通：主后端排队、独立服务推理、分类栅格校验、八类 GeoJSON 发布和原图／结果瓦片。记录见 output/oem-integration-1795679123/report.json；其中使用测试配准坐标，未验证实际在线影像源定位或识别准确率。CUDA 路径尚未实测。