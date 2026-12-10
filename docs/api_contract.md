# API 1.0 接口说明

本机后端默认地址为 `http://127.0.0.1:8000`，前端通过同源 `/api` 代理访问。完整字段、必填项和响应模型见运行中的[交互文档](http://127.0.0.1:8000/docs)与 [OpenAPI JSON](http://127.0.0.1:8000/openapi.json)。请求和响应模型按业务存放在 [schemas/](../map_back/app/schemas/)。

## 接口速查

路径参数 `{id}` 表示相应资源的实际 ID。除日志和下载外，接口以 JSON 交换数据。

| 资源 | 方法与路径 | 用途 |
| --- | --- | --- |
| 服务 | `GET /api/health`、`GET /api/version` | 健康及服务、API、模型、数据版本 |
| 图层目录 | `GET /api/layers/catalog` | 底图、内置和自定义层的统一目录，含版本、计数、单位和状态 |
| 地图状态 | `PATCH /api/layers/catalog/{id}/map-state` | 保存加入、显隐、透明度及二维顺序 |
| 自定义登记 | `GET /api/layers`、`POST /api/layers` | 列出或创建登记 |
| 自定义登记 | `PATCH /api/layers/{id}`、`DELETE /api/layers/{id}` | 修改完整登记信息或删除登记，文件保留 |
| 自定义状态 | `PATCH /api/layers/{id}/map-state` | 修改自定义层的加入、显隐和透明度 |
| 上传 | `POST /api/layers/upload` | multipart 上传 GeoJSON 或 3D Tiles ZIP，校验后建立资产和登记 |
| 上传限制 | `GET /api/upload-limits` | 当前 GeoJSON、ZIP、解压总量和归档条目上限 |
| POI 快照 | `PUT /api/layers/{id}/poi-data` | multipart 提交 `file`、编辑时的 `asset_id` 和 `version`，发布新的受管快照并更新当前图层 |
| POI 单点变更 | `POST /api/layers/{id}/poi-features` | JSON 提交单点新增、修改或删除，由服务端流式重写新快照 |
| 地图视野 | `POST /api/map/viewport` | 固定资产版本的受控显示副本，携带原始对象身份及截断标志 |
| 附近点 | `POST /api/map/nearby` | 指定图层版本内按 WGS84 地表距离排序的 POI 或普通点 |
| 地图轻量详情 | `GET /api/map/objects/{id}` | 地点卡片属性及坐标，避免传输完整线面几何 |
| 资产 | `POST /api/assets/register` | 登记 HTTP(S) 或已有受管入口，重复位置返回 409 |
| 资产 | `GET /api/assets`、`GET /api/assets/{id}` | 列表、元信息、文件清单及引用 |
| 资产版本 | `GET /api/assets/{id}/versions`、`GET /api/assets/{id}/versions/{version}` | 固定版本及文件清单 |
| 资产 | `DELETE /api/assets/{id}`、`GET /api/assets/{id}/download` | 按引用保护删除，或下载完整资源 |
| 资产对账 | `POST /api/assets/reconcile` | 刷新受管文件目录快照 |
| 统计 | `GET /api/stats/overview` | 资产、对象、运行、容量、类型和七天新增统计 |
| 对象 | `GET /api/objects`、`GET /api/objects/{id}`、`GET /api/objects/summary` | 列表、原始详情、同范围统计 |
| 范围选择 | `POST /api/objects/select` | Polygon 真实相交与裁剪，返回分页对象 |
| 时间 | `GET /api/layers/{id}/times`、`GET /api/timeseries` | 可用时次及固定版本时序值 |
| 场景 | `GET /api/scenes`、`POST /api/scenes`、`GET /api/scenes/{id}` | 场景列表、创建和详情 |
| 场景 | `PUT /api/scenes/{id}`、`DELETE /api/scenes/{id}` | 带 `If-Match` 完整替换或删除 |
| 收藏 | `GET /api/bookmarks`、`POST /api/bookmarks` | 地区、点位和工作区收藏 |
| 收藏 | `PATCH /api/bookmarks/{id}`、`DELETE /api/bookmarks/{id}` | 改名或删除，保留关联场景和运行 |
| 排水 | `GET /api/drainage/model`、`GET /api/drainage/packages`、`POST /api/drainage/packages` | 读取演示模型、列出或导入标准数据包 |
| 排水 | `GET /api/drainage/runs`、`POST /api/drainage/runs`、`GET /api/drainage/runs/{id}` | 列出、计算或读取历史运行 |

## 通用规则

GeoJSON 使用现有上传接口，`category` 只表示目录分组，文件可混合点、线和面。上传及兼容 POI 快照接口的大小上限由 `MAP_UPLOAD_GEOJSON_MAX_MIB` 配置，默认为 1 GiB（1,073,741,824 字节），成功返回更新后的图层登记。若编辑时的资产引用已过期，返回 `409 POI_SNAPSHOT_CONFLICT`，客户端应重新加载后编辑。

`GET /api/upload-limits` 返回四项整数：`geojson_max_bytes`、`zip_max_bytes`、`zip_expanded_max_bytes`（单位均为字节）及 `zip_max_entries`（含目录）。仅返回上传限制，不返回其他环境配置。上传弹窗据此显示限制并校验文件大小，后端仍执行最终检查。

- JSON 使用 UTF-8。接口时间须带时区并按 UTC 输出；GeoJSON 使用 WGS84 经纬度，可选高程为米。相机位置经纬度为度、高度为米，`heading/pitch/roll` 为弧度。
- 资产引用形如 `{"asset_id":"实际资产ID","version":"1.0.0"}`。发布版本不可变，与 `tileset.json` 的格式版本独立。
- 分页结构为 `{"items":[],"total":0,"page":1,"page_size":20}`，默认每页 20、最多 100；`total` 为筛选后、分页前数量，排序包含稳定 ID。
- `GET /api/assets` 只有显式传 `page` 或 `page_size` 才返回分页结构，否则保留旧数组。图层目录、自定义图层和收藏列表也返回数组；对象、场景和 OEM 任务使用分页。
- 未知体积、范围、语义、置信度和数值使用 `null`，真实数值 0 保留。
- HTTP 头 `X-Trace-ID` 与错误体 `trace_id` 对应服务请求日志；场景响应另提供 `ETag`。

### 错误

```json
{"code":"ASSET_IN_USE","message":"资产被场景引用","detail":{"references":[{"type":"scene","id":"scene-example","name":"示例场景","version":1,"asset_version":"1.0.0"}],"reference_count":1},"trace_id":"示例诊断ID"}
```

`detail` 保留字符串、数组或对象的原有形状。

| HTTP | 常见 code | 处理依据 |
| --- | --- | --- |
| 400 | `INVALID_ARGUMENT`、`IF_MATCH_REQUIRED`、`INVALID_IF_MATCH`、`INVALID_IDEMPOTENCY_KEY` | 参数格式或必需请求头 |
| 403 | `FORBIDDEN`、`ASSET_PROTECTED` | 访问条件或默认资源保护 |
| 404 | `ASSET_NOT_FOUND`、`ASSET_VERSION_NOT_FOUND`、`LAYER_NOT_FOUND`、`OBJECT_NOT_FOUND`、`SCENE_NOT_FOUND`、`NETWORK_NOT_FOUND`、`RUN_NOT_FOUND` | 资源及固定版本是否存在 |
| 409 | `ASSET_IN_USE`、`ASSET_ALREADY_REGISTERED`、`ASSET_CONTENT_CHANGED`、`ASSET_UNAVAILABLE`、`OBJECT_INDEX_UNAVAILABLE`、`POI_SNAPSHOT_CONFLICT`、`SCENE_VERSION_CONFLICT`、`IDEMPOTENCY_CONFLICT`、`RUN_TERMINAL` | 引用、资源状态、版本或幂等冲突 |
| 413 | `PAYLOAD_TOO_LARGE` | 上传或解压总量超限 |
| 422 | `VALIDATION_ERROR`、`CONTENT_INVALID`、`INVALID_NODE`、`INVALID_EDGE`、`ORDER_UNSUPPORTED` | 字段、几何、正式边及排序条件 |
| 500 | `INTERNAL_ERROR` | 按诊断 ID 查询后端日志 |

字段校验使用 `VALIDATION_ERROR`，文件内容校验通常使用 `CONTENT_INVALID`；其他业务错误按具体 code 处理。前端网络或响应体断流使用 `NETWORK_ERROR` 与 `client-` 诊断 ID，解析失败使用 `INVALID_RESPONSE`。网络错误时，写入结果可能未知，重试须遵循幂等规则。

## 图层、资产与引用

目录参数 `campus=university-town|huangpu` 选择默认资源，默认大学城。切换校区共用默认图层状态，替换对应资产绑定。`category` 为 1 至 80 字的分组名称，原样返回。图层、固定资产版本及资产输出增加只读 `display_summary`，分别统计 `poi/road/point/geometry/empty`，`normalized` 记录清理的空成员数量。对象输出的 `display_kind` 和视野响应的 `__display.kind` 使用相同类型。POI 要求地点语义及有效名称；名称按 `name:zh/名称/名稱/name` 顺序跳过空白和占位值，无名地点归为普通点。索引内部记录识别规则版本，旧记录从已有索引分批更新，不改变对象或资产身份。

地图状态字段为 `map_attached/map_visible/map_opacity`。目录状态接口的 `order` 是从 0 开始的完整目录目标位置，较小值显示更靠前；后台原子重排。排序仅支持已核对的二维 GeoJSON，三维瓦片、拉伸面、含 Z 几何及未知远端资源返回 `orderable=false`，调整顺序返回 422。

3D Tiles 高度设置包含 `tiles_align_to_terrain`（可空布尔值）、`tiles_height_offset_m`（有符号米值，默认 0）和 `tiles_ground_anchor`（可空手动锚点，包含 WGS84 `longitude`、`latitude` 及原始椭球高 `height`，高程单位为米）。开启对齐时优先使用手动锚点，空锚点使用固定版本模型的原点。`false` 关闭对齐并继续应用手动偏移。PATCH 省略字段时保留已保存值。内置三维模型按 `campus` 保存高度设置。

普通图层的对齐开关缺省或为 `null` 时按开启处理。旧场景的对齐开关缺省或为 `null` 时，有锚点沿用锚点，无锚点按原始高度加偏移恢复。新保存的 3D Tiles 场景状态包含明确的开关、锚点和偏移。

上传字段与限制以实时 Schema 和[数据与模型说明](数据与模型说明.md)为准。`POST /api/assets/register` 的 `location` 接受 HTTP(S) 或已有 `/data-files/` 入口；原始磁盘路径不开放。外部资源只记录元信息，`ready` 表示登记可用，实际渲染取决于浏览器和远端服务。

资产列表支持 `type/status/q/from/to/sort`；关键词按字面匹配 ID、名称、原文件名及来源，日期须带时区并包含端点。`sort=byte_size|-byte_size` 按体积排序，未知外部体积置末。分页列表和统计读取目录快照，详情检查实际文件；显式对账刷新磁盘变化。旧数组模式在未提供筛选或排序时逐项检查文件。

| 来源 | 状态与删除行为 |
| --- | --- |
| 默认资产 | `source_kind=default, protected=true`，实体禁止删除，允许移除地图或登记 |
| 上传资产 | 解除全部引用后删除台账与文件 |
| 外部资产 | 解除引用后只删除台账 |

资产响应以 `current_version` 表示当前版本，图层以 `asset_version` 固定绑定。改名或扫描保持既有绑定。版本状态为 `ready/missing/unsafe`；旧资产状态为 `active/deleting/delete_error/missing/unsafe`，其中 `active` 对应可用版本 `ready`。

资产详情及版本响应的 `files=[{path,size}]` 保存相对文件路径与字节数，路径分隔符为 `/`；外部资产返回空清单。资产来源由资产 ID、版本及 3D Tiles 的 `revision` 标识，扫描和下载检查文件清单与大小。

历史上传的 network/unknown 类型 JSON 可通过原文件下载接口获取，返回 `application/json`，删除沿用引用保护。它们不因旧路网退役被删除，也不直接套用 GeoJSON 的七天清理；GeoJSON 原件到期后返回 `410 SOURCE_EXPIRED`，仍可使用版本快照导出。

`bounds` 为 WGS84 西、南、东、北及可选高程，跨日期变更线允许 west 大于 east。统计只计算可测得的本地容量；对象数取可用资产当前版本，同资产多个登记计一次，历史版本元信息保留。

删除冲突返回逐版本引用明细。`type=scene` 包含场景 ID、名称、版本和资产版本，`type=run` 包含运行 ID 及快照信息；旧图层引用保留 `id/name`。独立引用者数量与明细条数分别计算，同一场景引用两个版本对应一个场景、两条明细。

## 对象与空间查询

GeoJSON 对象 ID 由资产 ID、版本和原始 Feature 序号生成 UUID5；重复原生 Feature ID 也能定位。`feature_index` 从 0 开始，`properties` 保留原始属性，缺少名称、高度、等级或置信度时返回 null。

列表和统计支持 `asset_id/version/layer_id/type/q/bbox/time/resolution/campus`，列表另含分页。默认读取可用资产的当前版本；按图层读取其固定版本，绑定冲突返回 422。`q` 按字面搜索对象 ID、名称和属性，`type` 精确匹配。

列表可传 `focus_id`，按当前筛选和每页条数返回该对象所在页。对象不在该结果集时返回 404 `OBJECT_NOT_FOUND`。范围选择传 `include_summary=true` 时，响应同时返回 `summary`，统计覆盖整个裁剪结果，字段与 `GET /api/objects/summary` 相同。

`bbox=west,south,east,north` 真实相交并裁剪几何，west 大于 east 时覆盖日期变更线两侧。多边形选择示例中的资产 ID 需替换为实际值：

```json
{"geometry":{"type":"Polygon","coordinates":[[[113,23],[114,23],[114,24],[113,23]]]},"asset_id":"实际资产ID","page":1,"page_size":20}
```

同时给 bbox 时取交集。多边形包含空洞与边界计算，未闭合、自交或坐标非法返回 422。裁剪后的代表点用于定位；详情返回完整原始几何。统计计算对象数、WGS84 椭球面积及已有高度范围；列表与统计使用相同筛选和裁剪规则，各次请求分别使用一致读快照。裁剪到线或点的原面面积为 0。

普通 3D Tiles 返回一个 `type=model, semantic_source=geometry_model` 的模型资源对象，`feature_index/geometry` 为空。缺少可查询几何的资源不参与范围筛选；外部对象索引不可用返回 409 `OBJECT_INDEX_UNAVAILABLE`，本地资产异常返回 `ASSET_UNAVAILABLE`。

传 `time/resolution` 时，对象附 `temporal={time,resolution,unit,value,missing}`，静态对象为 null，原属性保持。分辨率默认 hour，可选 day。

## 地图视野与 POI

`POST /api/map/viewport` 请求绑定图层和资产版本，例如：

```json
{"layer_id":"实际图层ID","asset_id":"实际资产ID","version":"1.0.0","campus":"university-town","bbox":[113.3,23.0,113.4,23.1],"width":1280,"height":720}
```

`bbox` 按西、南、东、北排列，支持跨日期变更线；`width/height` 为 1 至 16,384 的画布像素尺寸。可选 `meters_per_pixel` 为正有限地面米/像素，缺省按视野范围估算。响应为 `FeatureCollection`，另含 `truncated`。每个 Feature 的 `id` 为原始对象 UUID，`__object` 包含 `object_id/feature_index/asset/weight`，`properties` 保留原属性。显示序号不得用于重新生成对象 ID。单次每图层最多 2,000 个要素、100,000 个顶点、10 MiB；`truncated=true` 时客户端提示放大。道路仅裁剪及清理完全重复坐标，保留所有转折；普通非道路线面继续允许显示简化，原始几何可由原对象接口读取。

道路先按比例尺筛选。名称、编号和桥隧层级等属性兼容的二度连接线段组成显示线组，再按等级用完整线组应用预算。放不下的线组整组省略，并返回 `truncated: true`。其 `id` 为代表来源对象 UUID，`__object.source_object_ids` 列出原始分段，`__display.road_class/road_rank` 提供制图等级。`POST /api/map/road-pick` 接收同一图层引用、`object_ids`（最多 2,000 项）及 `longitude/latitude`，返回距离点击位置最近的原始对象和原始几何。分析路网仍使用原始分段。

地点先按语义类别、有效名称和比例尺确定背景显示资格，再使用约 32px 的稳定网格，每格按显式权重、语义优先级及稳定 ID 选一个代表点。权重取 `importance/weight/priority` 首个有限数值，默认 0。`__display.poi_category/priority/name` 提供地点类别、优先级和名称。静态普通点不进入背景视野响应；包含时序数据的版本保留点几何。附近查询使用完整索引。

```json
{"layers":[{"layer_id":"实际POI图层ID","asset_id":"实际资产ID","version":"1.0.0"}],"longitude":113.366746,"latitude":23.043612,"radius_m":1000,"limit":20}
```

`POST /api/map/nearby` 的 `layers` 最多 100 项，客户端提交已加入且可见、包含所选点类型的图层，每项可指定 `campus`。可选 `display_kinds` 为 `poi`、`point` 的列表，省略时默认 `["poi"]`，空列表返回空结果。半径默认且最大 1,000 米，数量默认且最大 20。返回 `{"items":[],"unavailable_layers":[]}`，对象含 `display_kind`、`layer_id` 和 `distance_m`，按地表距离、对象 ID 稳定排序。背景隐藏点参与查询，MultiPoint 按最近成员计距且每个对象返回一次，无几何对象不参与。无可用本地索引的图层列于 `unavailable_layers`。

`GET /api/map/objects/{id}` 返回轻量对象字段，Point 保留点几何供编辑，线面 `geometry=null`，保留原属性、坐标及 `feature_index`。已有 `GET /api/objects/{id}` 继续返回完整原始几何。

`POST /api/layers/{id}/poi-features` 使用编辑时的预期引用和单点操作：

```json
{"asset_id":"编辑时的资产ID","version":"1.0.0","operation":"update","object_id":"实际对象UUID","feature":{"type":"Feature","geometry":{"type":"Point","coordinates":[113.366746,23.043612]},"properties":{"name":"示例地点","category":"餐饮","address":"示例路"}}}
```

`operation` 为 `add/update/delete`。修改、删除须指定 `object_id`，新增、修改须指定 Point `feature`。接口支持本地上传且未受保护的 GeoJSON 单点要素。服务端保留混合文件中的其他要素与属性，发布新快照并返回图层登记。提交及最终发布检查资产版本，冲突返回 `409 POI_SNAPSHOT_CONFLICT`。新建地点可用 `object_type=poi` 明确地点语义。

## 地图场景与 OEM 遥感解译

普通地图场景继续使用 `/api/scenes`，保存相机、图层固定资产版本及时间。更新或删除带 `If-Match: "当前版本"`；冲突返回 409。带收藏引用的场景需先解除收藏。图层快照包含可选 `group_id/group_name/class_id`，保留专题分组。

旧 `/api/networks` 和 `/api/runs` 接口已移除。普通场景的旧兼容字段仅接受空路网、空起终点、空阻断列表及空运行 ID。

旧路网退役仅清理内置/生成的 network 资产及运行产物，不生成退役备份。用户上传资产、原件及版本保留，数据库迁移不恢复已删除的旧路网文件。

| OEM 接口 | 行为 |
| --- | --- |
| `GET/POST /api/oem/tasks` | 分页任务列表／创建任意名称任务 |
| `GET/PATCH /api/oem/tasks/{id}` | 详情／改名 |
| `GET /api/oem/models` | FasterSeg／SparseMask 的模型 ID、版本、可用状态与原因；available=null 表示服务未连接，允许先排队 |
| `GET/POST /api/oem/tasks/{id}/batches` | 批次列表／multipart manifest 与 files 提取影像，返回 prepared |
| `GET /api/oem/batches/{id}` | 状态、阶段、进度、来源、定位信息和结果资产 |
| `GET/POST /api/oem/batches/{id}/results` | 列出识别记录／传 model_id 新增识别，复用本批原图；支持 Idempotency-Key |
| `GET /api/oem/results/{id}`、`POST /api/oem/results/{id}/{cancel或retry}` | 独立识别状态、模型版本和分类资产／取消或重试 |
| `POST /api/oem/batches/{id}/result-choice-preview` | 传 keep_result_id，返回新旧结果、清理与保留资产、will_publish 和 preview_token |
| `POST /api/oem/batches/{id}/result-choice` | 传 keep_result_id、preview_token 和幂等键，返回 202 持久操作；确认后保留所选结果并清理另一份 |
| `POST /api/oem/batches/{id}/submit` | 明确提交后进入 queued；重复提交返回同一批次 |
| `POST /api/oem/batches/{id}/cancel`、`retry` | 取消／对失败或取消批次重试 |
| `POST /api/oem/batches/{id}/publish` | 由批次所属任务决定成果组，携带 expected_version 和可选 result_id（默认当前保留结果）；拒绝跨任务发布 |
| `GET /api/oem/groups`、`GET/PATCH /api/oem/groups/{id}` | 唯一任务归属、八类图层、面积占比／同步任务与活动分组改名 |
| `GET /api/oem/comparison` | batch_id+可选 result_id 或 group_id+version；批次原图 URL 只绑定批次及 placement_revision，分类 URL 固定 result_id，整体 URL 固定发布版本 |
| `GET /api/oem/tiles/{original或result}/{z}/{x}/{y}.png` | 透明 PNG 瓦片，原图与分类采用相同覆盖顺序 |

准备影像及发布支持 1–200 字符 `Idempotency-Key`，同键不同内容返回 409。发布预期版本不匹配返回 409，刷新区域组后重试。批次处理与发布分开：识别成功不自动改变地图。

批次返回 current_result_id、pending_result_id、active_result_id 和 results；结果独立保存 model_id/model_version、状态、分类资产及统计。同批次最多一个运行作业，待取舍时禁止新识别。旧 submit/cancel/retry 接口保留，首次旧请求默认 FasterSeg。

批次原图瓦片只读取保存的输入影像及其有效掩膜，不依赖某次分类结果；切换识别记录不改变原图 URL。三栏对比复用现有 comparison 接口，分别绑定当前保留和待取舍的结果，无新增业务接口或数据库迁移。

确认保留新结果时，已发布批次替换本批贡献并按最新发布顺序合并，成功后统一切换八类、统计和整体对比；未发布批次只保留结果。发布失败保留旧地图和新旧结果，清理失败可重试。历史成果以 contributions 固定批次、结果、原图及分类资产，不随当前结果切换。

资产类型新增 raster，来源新增 generated；栅格不作为普通 GeoJSON 图层登记，分类面沿用现有资产、索引和地图图层流程。资产返回 `origin/oem_task_id/oem_task_name/oem_batch_id/oem_result_id/oem_role`，图层返回 `origin/task_id/group_id/class_id`，归属不按名称或 generated 推断。统计兼容字段 run_count 统计已进入识别流程且未删除的批次，排除 positioning/prepared。

| 管理与上传接口 | 行为 |
| --- | --- |
| `GET /api/oem/{tasks或batches}/{id}/deletion-preview` | 批次、图层、清理/保留资产和 preview_token |
| `DELETE /api/oem/{tasks或batches}/{id}` | JSON 传 preview_token，返回 202 持久操作；使用 Idempotency-Key |
| `POST /api/oem/task-deletion-preview` | `{ids:[…]}` 或 `{all:true}`，返回服务端完整任务集合与影响数量 |
| `DELETE /api/oem/tasks` | `{ids:[…],preview_token}` 与幂等键，原子登记批量任务删除操作 |
| `GET /api/oem/operations`、`GET /api/oem/operations/{id}` | 查询 queued/running/succeeded/failed、阶段、错误与待清理项 |
| `POST /api/oem/operations/{id}/retry` | 重试失败操作；清理失败只继续清理，不重复撤回 |
| `POST /api/oem/tasks/{id}/images` | multipart file，1 GiB 上限；返回 positioning 批次、原始资产与影像尺寸/坐标信息 |
| `GET /api/oem/batches/{id}/image-preview` | EXIF 方向归一的原图预览，控制点以完整原图像素记录 |
| `POST /api/oem/batches/{id}/placement-preview` | `{mode:embedded或control_points,points:[{x,y,longitude,latitude}],geometry?:Polygon}`；返回配准叠加图、范围与 errors_m/rmse_m |
| `POST /api/oem/batches/{id}/prepare-image` | 确认定位与可选内部选区，生成地理配准输入，状态变为 prepared；此前禁止 submit |
| `GET /api/management/tree` | kind=layers/assets，parent 节点 ID，page/page_size 与筛选；返回文件夹/叶子和完整 count |
| `POST /api/management/selection-preview` | `{kind,rules:[{node,selected}],query,nodes}`；按规则顺序选择/排除全部匹配成员，返回完整数量、节点选中数、阻止引用及 preview_token |
| `POST /api/management/selection` | 上述选择加 action/preview_token；图层支持 attach/detach/show/hide，资产支持 delete；范围变化返回 409 |

树筛选支持 q、type、status、source_kind、source、task_id、from/to 和 sort。展开与分页不限制父节点操作范围；资产一份一叶，版本留在详情。OEM 单类图层只允许地图状态操作，普通登记编辑/删除接口返回 409。

删除已发布批次按当前成果记录的原发布顺序重建，成功后统一切换八类、统计与整体对比；空集合清空活动图层。场景与有效历史发布引用保护资产，引用类型包含 oem_batch/oem_result/oem_publication。删除任务不删除场景或收藏。晚到推理结果只进入清理，不重新登记。

推理服务 `DELETE /v1/jobs/{id}` 保持取消语义；加 `?purge=true` 请求清理。运行中返回 pending，释放文件后清理，完成返回 `purged:true`；404 视为已清理。`GET /health` 返回 `job_purge:true` 表示支持清理协议。

`GET /health` 同时返回 `worker_alive/storage_ready/error`；`ready` 要求存在可用模型、队列存活且存储可写。队列或存储不可用时提交返回 503。主平台保留各次重试的远端任务 ID，删除或舍弃结果时逐一清理，失败项可重试。

推理服务 `GET /v1/models` 返回各模型可用状态；`POST /v1/jobs` 接收 image、model_id（默认 fasterseg）及可选 model_version。作业和产物均携带实际模型 ID/版本，幂等键不能跨模型复用；健康接口同时返回 models。两种模型共用单任务队列，按需切换，不自动替换用户选择的模型。

独立服务地址和令牌通过主后端环境配置，跨机器无需共享磁盘；服务契约和状态恢复见 [OEM 服务说明](../oem_service/README.md)。

## 排水仿真

- `POST /api/drainage/packages` 以 multipart 字段 `file` 上传 ZIP，成功返回 `201` 和校验、修复记录。上传上限取全站 `MAP_UPLOAD_ZIP_MAX_MIB` 与 40 MiB 中的较小值，超限返回 `413`。排水包解压总量上限为 40 MiB，单个成员文件上限为 20 MiB。
- `GET /api/drainage/packages/{id}/download` 下载原包，`GET /api/drainage/packages/{id}/prepared-download` 下载处理后的数据包。
- `POST /api/drainage/runs` 接收 `package_id` 或固定版本的 `pipe_asset`（可同时指定 `node_asset`），并按所选模型读取降雨、设计和评价参数。四情景评价使用 `uploaded-network-assessment-v6`。计算成功返回 `201` 和运行记录。
- `GET /api/drainage/runs/{id}` 读取运行结果，`GET /api/drainage/runs/{id}/download` 下载同一结果的 JSON。

数据包结构和模型适用范围见[排水专题说明](排水专题说明.md)。

## 时序与工作区收藏

### 时序

`GET /api/layers/{id}/times` 返回按 UTC 升序排列的时间字符串数组，静态层为 `[]`；支持 `asset_id/version/campus`。`GET /api/timeseries` 必填 `layer_id/time`，可传 `resolution=hour|day`、bbox 和相同版本参数。

快照以资产版本、时刻和对象 ID 固定，查询只读。hour 精确命中请求时次；day 按 `Asia/Shanghai` 自然日对已有非空小时值取均值，返回当天北京时间零点对应的 UTC。缺少快照返回 409 `TIMESERIES_UNAVAILABLE`，未知图层/版本返回 404，错绑或无时区时间返回 422。

`TimeSeriesOutput` 包含 `layer_id/asset/time/resolution/unit/items`。有值项返回原几何或 bbox 裁剪几何，缺测项返回 `geometry=null,value=null,missing=true`；真实 0 为 `value=0,missing=false`。静态图层保持原资源，动态更新仅调整专题实体与属性。

### 收藏与链接

收藏支持 `kind=region|point|scene`。地区和点位沿用位置字段，`state=null`；工作区收藏位置字段为 null，state 保存 `page/scene_id/scene_version/run_id/time/resolution/camera/comparison`，page 为 map，comparison 仅供地图双视图使用。

创建前由前端保存独立场景，后端在同一写事务校验场景和版本；`state.run_id` 仅接受 null。冲突返回 409 `SCENE_VERSION_CONFLICT`。改名保留状态和创建时间，删除收藏保留场景和资产；失效引用继续出现在列表供诊断。

已捕获场景保留的旧图层绑定可通过 `layer_id/asset_id/version` 查询对象与时序，服务核对该场景的图层及资产引用；没有对应引用的错绑仍返回 422。

前端链接参数包括 `scene/v/run/t/resolution/camera/compare_t/compare_resolution`，位于 URL 查询部分，页面由 hash 指定。生成链接使用 UTC；读取无时区 t 时按北京时间解释，传给后端前转换为带时区时间。链接解析及生成见 [workspaceState.ts](../map/src/router/workspaceState.ts)。

## 完整 GeoJSON、显示归档与原文件保留

本地 GeoJSON 上传成功后，完整快照与对象索引在同一事务提交。完整快照保存原始几何、属性、要素 `id`、外来成员及集合元数据，并保留 `properties=null` 与空对象的区别。对象身份由资产、固定版本和原始 `feature_index` 决定，不随视野筛选或显示抽稀改变。

| 接口 | 行为 |
| --- | --- |
| `GET /api/assets/{asset_id}/versions/{version}/geojson` | 按原始索引顺序、固定批次流式导出完整快照，返回 `application/geo+json` 和下载文件名 `data.geojson` |
| `GET /internal/render-source/{asset_id}/{version}` | 供切片服务读取相同版本输入，须携带 `Authorization: Bearer {CITY_TILE_TOKEN}`；每个要素临时增加 `__object={object_id,feature_index}` |
| `GET /api/assets/{asset_id}/versions/{version}/render` | 返回显示任务描述，无任务时返回 null；可通过 `category` 选择显示配置 |
| `POST /api/assets/{asset_id}/versions/{version}/render/retry` | 重试失败或已取消任务；可传 `category`，不适用的版本返回 409 `RENDER_NOT_APPLICABLE` |
| `POST /api/assets/{asset_id}/versions/{version}/render/cancel` | 取消排队或执行中的显示任务，地图继续使用当前视野接口 |
| `GET /api/render-files/{key}/map.pmtiles` | 下载已发布 PMTiles，支持 Range 和 ETag；归档整体不使用 gzip 编码 |
| `POST /api/map/road-groups` | 接收图层引用、`render_key` 和最多 2,000 个原始 `object_ids`，返回对应的 `groups=[{group_id,object_ids}]`；用于框选原始路段后高亮合并显示线，校验资产版本归属 |
| `GET /api/stats/storage` | 返回源文件、显示产物、数据库和临时文件的物理空间分项，与事务一致的目录统计分开读取 |

导出保留 GeoJSON 语义，不保证与上传文件字节一致。内部输入通过 `X-Source-Asset-Id`、`X-Source-Version` 和 `X-Feature-Count` 响应头标识来源与要素数，`__object` 仅用于传输对象身份；原要素中同名的用户数据仍保留在完整快照及公开导出中。未知或不可用版本返回 404 `ASSET_VERSION_NOT_FOUND`，尚无已验证完整快照返回 409 `SNAPSHOT_UNAVAILABLE`；内部凭据缺失或错误返回 401。

显示描述包含 `key/status/stage/error/profile/recipe/manifest/url/byte_size/source_state/source_expires_at`。只有 `status=succeeded` 时提供归档 URL。显示配置固定为版本化 recipe，同一来源版本、profile 和 recipe 复用任务；用户选择的道路显示等级不改变产物键。

适用的本地上传普通 GeoJSON 首次成功发布显示产物后，设置七天原文件保留期。重试不延长该版本期限。清理前确认完整快照、显示产物及原文件路径与大小。失败、排队、迁移未验证或原文件清单不符时保留原文件。默认资源、外部资源、建筑拉伸、时序和 3D Tiles 不参与自动清理。

清理后 `source_state=expired`。`GET /api/assets/{asset_id}/download` 返回 410 `SOURCE_EXPIRED`，完整 GeoJSON 导出、对象查询及 POI 编辑继续使用完整快照。原文件到期不将资产标记为 missing。使用规范化的 GeoJSON 版本入口作为图层 `url`，可以登记到该固定版本。删除资产仍受图层、场景和识别批次引用保护；成功删除会取消显示任务并清理正式产物。
