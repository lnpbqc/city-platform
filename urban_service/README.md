# 城市区域表征推理 worker

`urban_service` 是独立的本地 HTTP 推理服务，按已登记模型包声明的受信任适配器执行真实推理。它只返回逐网格预测值，不负责运行记录、留出范围解析、标签读取、指标计算或前端展示。

- 默认监听：`127.0.0.1:18747`（仅回环地址）
- 首个适配器：`torchscript / comsre-tabular-v1 / 1.0`
- 当前状态：worker 独立可运行；模型协议已加入 `evaluation_protocol.holdout`，ComSRE 标准包 `1.0.1` 已登记；`map_back` 已接入运行时探测、运行 API/后台队列、`infer`/`evaluate` 与结果落盘。验证页、地图图层和部署脚本尚未接入

## 架构与边界

| 组件 | 职责 |
| --- | --- |
| `urban_service`（本目录） | 探测运行时能力；按模型包声明加载受信任适配器；读取只读模型/数据包；执行推理；返回 `raw_prediction` 与 `prediction` |
| `map_back`（后续接入） | 选择模型/数据包、解析留出范围与输出网格、管理运行队列与记录、读取标签、计算指标、保存结果文件 |
| 前端验证页（后续接入） | 发起运行、轮询状态、展示指标与结果 |

worker 的核心代码不包含“罗湖”“深圳”或具体留出标签的分支；这些内容只出现在 `comsre-tabular-v1` 适配器所实现的输入 schema 名称与格式中。模型通过 `runtime.config` 声明种子、嵌入维度、裁剪规则，通过 `tasks` 声明任务；数据通过 `input_contract` 声明实体与特征文件。

**worker 明确不做的事：**

- 不读取 `labels/` 或 `ground_truth.csv`，不解析 `evaluation_protocol.holdout`；
- 不决定哪些网格参与评估，不计算 R²、MAE、RMSE 或误差；
- 不写运行记录、结果文件或数据库；
- 不执行上传包中的 `.py`、依赖或安装脚本；
- 不硬编码任务列表、种子、裁剪值或输出网格。

## 安装与启动

需要 Python 3.12、CPU 版 PyTorch 2.9.1 与 NumPy 1.26.4。依赖和锁文件见 [pyproject.toml](pyproject.toml) 与 [uv.lock](uv.lock)。

在项目根目录（`city-platform/`）执行：

```powershell
uv sync --project urban_service --locked
Copy-Item urban_service\.env.example urban_service\.env   # 按需修改存储路径与令牌
.\urban_service\start.ps1
```

停止与重启：

```powershell
.\urban_service\start.ps1 -Stop
.\urban_service\start.ps1
```

启动脚本以 `--workers 1` 运行，PID 与日志写入 `urban_service/storage/`（`service.pid`、`stdout.log`、`stderr.log`）。`start.ps1` 的 `-BindHost`、`-Port` 参数可改监听地址，但建议保持回环地址。

也可以手动启动（必须从项目根目录运行，以便导入 `urban_service` 包）：

```powershell
urban_service\.venv\Scripts\python.exe -m uvicorn urban_service.api:app --host 127.0.0.1 --port 18747 --workers 1
```

健康检查：`GET http://127.0.0.1:18747/health`。接口文档：`/docs`。若手动修改了 `.env` 或启动脚本，请用 `start.ps1 -Stop` 后重启。

## 配置

环境变量见 [.env.example](.env.example)：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `URBAN_STORAGE_ROOT` | `../map_back/storage/representation` | 通用登记存储根目录，包含 `models/<id>/bundle`、`models/<id>/source.zip`、`data/<id>/bundle`、`data/<id>/source.zip`。相对路径以 `urban_service/` 为基准 |
| `URBAN_SERVICE_TOKEN` | 空 | 非空时，`POST /v1/infer` 必须携带 `Authorization: Bearer <token>`；`GET /health` 始终公开 |

生产/共享环境中请设置 `URBAN_SERVICE_TOKEN`，并与 `map_back` 的 worker 客户端配置保持一致。令牌只保护推理接口，不加密传输；服务只应监听回环地址或受控内网。

`map_back` 侧读取 `URBAN_SERVICE_URL`（默认 `http://127.0.0.1:18747`）与 `URBAN_SERVICE_TOKEN`；两项配置需与 worker 对齐，示例见 `map_back/.env.example`。

## 接口

### `GET /health`

公开，无令牌。示例：

```json
{
  "status": "ok",
  "ready": true,
  "service_version": "0.1.0",
  "api_version": "1.0",
  "adapters": [
    { "runtime_type": "torchscript", "adapter": "comsre-tabular-v1", "api_version": "1.0" }
  ],
  "runtime_versions": {
    "service_version": "0.1.0",
    "python": "3.12.7",
    "torch": "2.9.1+cpu",
    "numpy": "1.26.4"
  },
  "storage_available": true
}
```

`ready` 为 `storage_available` 且至少注册了一个适配器。`/health` 只表示服务可用；某模型能否运行还取决于 `torchscript / comsre-tabular-v1 / 1.0` 是否受支持、包是否存在、归档哈希是否一致，以及模型运行时声明是否与请求一致。

### `POST /v1/infer`

请求体（Pydantic 严格校验）：

```json
{
  "run_id": "example-run",
  "runtime": { "type": "torchscript", "adapter": "comsre-tabular-v1", "api_version": "1.0" },
  "model_package_id": "<模型包登记 ID>",
  "data_package_id": "<数据包登记 ID>",
  "model_archive_sha256": "<模型包 source.zip 的 sha256>",
  "data_archive_sha256": "<数据包 source.zip 的 sha256>",
  "tasks": ["population", "surface", "volume"],
  "seed": 42,
  "output_grid_ids": ["558", "619"]
}
```

字段说明：

- `run_id`：调用方生成的运行标识，仅用于响应回显与日志关联；worker 不持久化。
- `runtime`：调用方从模型清单 `runtime.type / runtime.adapter / runtime.api_version` 复制的选择器。worker 先按该三项从白名单解析适配器，再校验模型清单声明与之一致。
- `model_package_id` / `data_package_id`：登记 ID（存储目录名），不是模型包内的 `model_id` / `dataset_id`。格式为 `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`。
- `model_archive_sha256` / `data_archive_sha256`：登记记录中的归档 SHA-256（小写 64 位十六进制），worker 用它校验 `source.zip`。
- `tasks`：至少 1 个、最多 64 个、不重复；必须全部在模型包 `tasks` 中声明。
- `seed`：整数；必须属于模型包 `runtime.config.seeds`。
- `output_grid_ids`：至少 1 个、最多 100000 个、不重复、长度不超过 128，不能带首尾空白；必须全部存在于数据包 `id_order` 中。由调用方决定评估范围，worker 不替它选。

成功响应示例：

```json
{
  "run_id": "example-run",
  "adapter": { "runtime_type": "torchscript", "adapter": "comsre-tabular-v1", "api_version": "1.0" },
  "tasks": ["population", "surface", "volume"],
  "seed": 42,
  "inputs": {
    "model_package_id": "<模型包登记 ID>",
    "data_package_id": "<数据包登记 ID>",
    "model_archive_sha256": "<已校验的模型归档 sha256>",
    "data_archive_sha256": "<已校验的数据归档 sha256>",
    "encoded_row_count": 853,
    "output_count": 2
  },
  "runtime_versions": { "service_version": "0.1.0", "python": "3.12.7", "torch": "2.9.1+cpu", "numpy": "1.26.4" },
  "rows": [
    { "grid_id": "558", "task": "population", "seed": 42, "raw_prediction": 13737.0771484375, "prediction": 13737.0771484375 }
  ],
  "elapsed_ms": 123.4
}
```

返回保证：

- `rows` 按请求的 `tasks` 顺序、在每个任务内按 `output_grid_ids` 顺序排列；每个 `(task, grid_id)` 组合恰好出现一次。
- `raw_prediction` 是裁剪前的模型原始输出，`prediction` 是按模型声明规则裁剪后的预测；两者均为有限数值。
- `seed` 在每一行回显；`encoded_row_count` 是实际编码的数据行数（当前 ComSRE 为全部 853 行），`output_count` 是返回的预测行数（任务数 × 输出网格数）。
- 适配器返回缺行、重复行、未知任务/网格、非有限数值、错误 seed 或 `encoded_row_count` 异常时，worker 以 `500 ADAPTER_OUTPUT_INVALID` 拒绝，不会返回部分结果。

### 错误响应

所有错误采用同一结构：

```json
{ "code": "ARCHIVE_HASH_MISMATCH", "message": "包归档 SHA-256 与登记值不一致，拒绝执行", "details": {} }
```

常见错误码：

| HTTP | `code` | 场景 |
| --- | --- | --- |
| 401 | `UNAUTHORIZED` | 未配置令牌时不会出现；配置后缺少或令牌错误 |
| 404 | `PACKAGE_NOT_FOUND`、`PACKAGE_BUNDLE_MISSING`、`PACKAGE_ARCHIVE_MISSING`、`PACKAGE_MANIFEST_MISSING` | 包或包内关键目录/文件不存在 |
| 409 | `ARCHIVE_HASH_MISMATCH` | `source.zip` 哈希与请求中的登记值不一致 |
| 422 | `INVALID_REQUEST` | 请求体字段缺失、格式或范围不合法 |
| 422 | `UNSUPPORTED_RUNTIME` | 当前 worker 未注册该 `runtime` 组合 |
| 422 | `MODEL_RUNTIME_INVALID`、`MODEL_RUNTIME_MISMATCH` | 模型清单缺少有效 `runtime`，或与请求选择器不一致 |
| 422 | `MANIFEST_INVALID`、`MANIFEST_TYPE_MISMATCH`、`PACKAGE_FILE_INVALID`、`PACKAGE_FILE_MISSING` | 清单 JSON 非法、包类型错误、包内路径非法或文件缺失 |
| 422 | `COMSRE_CONTRACT_INVALID`、`COMSRE_FEATURE_INVALID`、`COMSRE_MODEL_INVALID`、`COMSRE_INFERENCE_FAILED` | ComSRE 适配器的契约、特征、产物或前向失败 |
| 500 | `ADAPTER_OUTPUT_INVALID`、`INTERNAL_ERROR` | 受信任适配器返回了不合格结果，或出现未预期内部错误 |
| 503 | `STORAGE_UNAVAILABLE` | 存储根目录不存在或不可用 |

## ComSRE 适配器行为

`comsre-tabular-v1` 只处理 `input_contract.schema_id == "shenzhen-grid-comsre-v1"` 的包，并只计算预测：

1. 校验模型/数据输入契约：schema、实体类型与标识字段、行数、模型 `required_features` 是否包含所需五项特征。
2. 从数据包的 `id_order` CSV 读取实体顺序（同时作为行索引顺序），要求无空值、无重复、列与 `entity.id_field` 一致。
3. 读取 `poi`、`source_matrix_norm`、`source_sum`、`destina_matrix_norm`、`destina_sum`（仅 `.npy`，`allow_pickle=False`）；校验形状、数值类型与有限值。数据包中声明但未使用的特征（如 `od_counts`）不读取。
4. 构造三个 float32 视图：POI 为 `N × D`；流出为 `[source_matrix_norm, source_sum.reshape(N, 1)]`；流入为 `[destina_matrix_norm, destina_sum.reshape(N, 1)]`。
5. 读取模型 `runtime.config.seeds`、`embedding_dim`、`heads_metadata`（裁剪下限优先取 `config.prediction_clip_min`，否则取元数据中的 `prediction_clip_min`），以及 `runtime.artifacts` 中的编码器和 Ridge 头。不执行包内代码。
6. 用 `torch.jit.load(..., map_location="cpu")` 从内存加载对应种子的编码器，`torch.inference_mode()` 下对**全部数据行**做前向，得到 `N × D` 表征。
7. 用对应种子的 Ridge 系数与截距计算 `raw = embedding @ coef + intercept`，按 `prediction = max(raw, clip_min)` 裁剪。
8. 按请求的 `tasks` 与 `output_grid_ids` 输出对应行；请求的网格先经 `id_order` 映射到行索引。

适配器不读取标签、不筛留出集、不计算指标，也不读取 `evaluation_protocol`。模型包 `comsre-holdout 1.0.1` 已按平台规范声明机器可读的 `evaluation_protocol.holdout`（罗湖 38 个网格）；该选择器由 `map_back` 在兼容性检查与运行编排阶段解析，再把解析出的 `output_grid_ids` 传给 worker。

## 安全边界

- **只读存储**：仅按登记 ID 与配置的存储根访问 `models/`、`data/` 下的 `bundle` 与 `source.zip`；包内文件路径必须是规范化的相对 POSIX 路径，禁止绝对路径、`..`、反斜杠、盘符与越界符号链接。
- **完整性校验**：校验 `source.zip` 的 SHA-256、`manifest.json` 的 UTF-8/JSON 严格性（拒绝重复键与 NaN/Infinity）及 `package_type`。数据/模型 bundle 已由平台登记校验；worker 当前不逐文件重算 `checksums.sha256`，后续可增加只覆盖实际读取文件的复核。
- **不执行包内代码**：不导入、不调用上传包里的 Python、依赖或安装脚本；只加载平台白名单适配器。TorchScript 来自已登记的受信任包，但 TorchScript 不是安全沙箱，不应允许不受信任用户直接向存储根投放权重。
- **网络与并发**：默认只监听 `127.0.0.1`；`/v1/infer` 可加 Bearer 令牌；进程内用锁串行推理，避免多个运行同时争抢 CPU/内存。启动脚本固定 `--workers 1`；如需多进程，需在编排层限流。
- **输出校验**：校验任务/网格组合完整、无重复、无越界、seed 一致、数值有限，并按请求顺序规范化；失败不会返回部分预测。

未包含（后续迭代）：运行超时与取消、请求体字节上限、进程级内存限制、多种子/全城预测、GPU、按文件校验和复核。当前设计给 `map_back` 留出的接口是“调用方选定输出网格 + 标签与指标留在编排层”。

## 测试与验收

```powershell
uv run --no-sync --project urban_service python -m pytest urban_service/tests -q
```

或直接使用虚拟环境：

```powershell
urban_service\.venv\Scripts\python.exe -m pytest urban_service/tests -q
```

测试目录：

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_storage.py` | 归档哈希、包 ID、路径穿越、JSON 严格性、类型校验 |
| `tests/test_api.py` | `/health`、鉴权、请求校验、包/运行时/哈希错误、适配器输出校验、错误封装、串行推理 |
| `tests/test_comsre_adapter.py` | 合成 Tiny TorchScript 包：三视图、全量编码、任务/网格顺序、裁剪、种子、1D 流量总量、元数据裁剪下限，以及契约/特征/产物失败路径；合成包故意不包含 `labels/` 和未使用特征文件 |
| `tests/test_real_packages.py` | 真实适配 ComSRE/深圳包与阶段一 `default_seed42_luohu_holdout.csv` 对比；删除 `labels/` 后预测不变；真实契约/哈希错误 |

真实包测试在演示包或参考 CSV 不存在时自动跳过；可用环境变量 `URBAN_REAL_PACKAGE_DIR`、`URBAN_REAL_REFERENCE_CSV` 指定位置。当前机器上运行结果为 **113 passed**。

### 真实包对比说明

- 测试通过的数据包 mapping 中 `region_label == "罗湖区"` 的 38 个网格得到 `output_grid_ids`，再传给 worker；worker 本身不读 `region_label`。3 个任务 × 38 网格 = 114 行；`encoded_row_count = 853`。
- 与阶段一 seed42 CSV 对比：113 项测试通过；114 行的 `raw_prediction` 与 `prediction` 在除 BLAS 舍入外的数值上一致。最终隔离环境使用 PyPI NumPy（OpenBLAS），与阶段一 Anaconda/MKL 的 float32 矩阵乘法存在舍入差：最大绝对差 `1.0`（出现在百万级预测值上），最大相对差约 `5e-7`；据预测与标签计算的 R² 与模型卡展示精度一致（约 `0.429 / 0.575 / 0.759`）。
- 删除数据包 `labels/` 目录后再次推理，`rows` 完全不变，证明 worker 的预测路径不依赖标签。

## 后续接入清单

1. 验证页：选择模型/数据包与模式（只预测 / 预测并评估）、发起运行与轮询、展示指标与逐网格结果、下载 CSV，并在运行时不可用或范围未解析时禁用。
2. 地图图层按 `run_id` 展示留出网格的预测/误差结果。
3. 部署脚本（`deploy/city.ps1`）纳入 `urban_service`、端口与两端共享令牌配置，更新部署文档。
4. 视需要加固：逐文件校验和、请求超时/取消、内存限制、多种子/全城预测。
