# 项目接入参考

链接从本文件定位仓库，指向查找入口，不是冻结接口。使用时核对源码、迁移和测试。前端目录为 `map/`，主后端为 `map_back/`。

## 前端与地图

| 入口 | 检查内容 |
| --- | --- |
| [App.vue](../../../../map/src/App.vue)、[workspaceRoute.ts](../../../../map/src/router/workspaceRoute.ts) | 顶层 hash 与懒加载；当前仿真入口直接加载 OEM。新增分发时保留旧专题，子页面使用稳定 ID，支持刷新和前进后退 |
| [OemWorkspace.vue](../../../../map/src/views/OemWorkspace.vue)、[OEM 模块](../../../../map/src/oem/) | 页面、API、任务、圈选、提交、对比和发布的样例；不复制固定八类或 OEM 专用路由 |
| [mapController.ts](../../../../map/src/map/mapController.ts)、[basemap.ts](../../../../map/src/map/basemap.ts) | Cesium、绘制、相机、纯底图来源及资源生命周期；通过控制器操作地图 |
| [LayerPanel.vue](../../../../map/src/components/layers/LayerPanel.vue)、[layerTree.ts](../../../../map/src/layers/layerTree.ts) | 图层分类、顺序、显隐及管理来源；切换列表不改变实际显示 |
| [DataManagerView.vue](../../../../map/src/views/DataManagerView.vue)、[LayerDialog.vue](../../../../map/src/components/layers/LayerDialog.vue) | 图层登记与资产目录分别管理；登记分类可选择和调整 |
| [图层类型](../../../../map/src/layers/types.ts)、[场景类型](../../../../map/src/workspace/sceneTypes.ts) | 新字段需覆盖 API 映射、保存与恢复，不能只在当前页面生效 |

新专题建立自己的视图、业务和 API 模块，仅新增实际需要的文件。展示名称可改，关联使用稳定 ID。

## 后端与存储

| 入口 | 职责 |
| --- | --- |
| [main.py](../../../../map_back/app/main.py) | 注册 Router、错误处理和 `/data-files` 文件入口 |
| [routers](../../../../map_back/app/routers/)、[schemas](../../../../map_back/app/schemas/)、[services](../../../../map_back/app/services/) | HTTP、输入输出模型、业务校验与事务文件操作；专题 API 使用独立命名空间 |
| [database.py](../../../../map_back/app/database.py)、[models 包](../../../../map_back/app/models/__init__.py) | 共用 SQLAlchemy Base 和 Session；默认 SQLite `catalog.db`，启用外键、WAL 和忙等待 |
| [migrations](../../../../map_back/migrations/) | Alembic 新增迁移；修改前检查已有归属与数据，不覆盖原 ID 和固定版本 |
| [lifecycle.py](../../../../map_back/app/services/lifecycle.py) | 后台队列启动与关闭，长任务不依赖请求或页面存活 |
| [OEM 服务模块](../../../../map_back/app/services/oem/) | 取图、队列、资产、发布与对比实例，不是其他专题必须继承的框架 |

主平台业务状态进入现有数据库；文件路径由 `MAP_STORAGE_DIR`／`FILES_DIR` 派生，临时产物与正式文件分开。数据库保存状态、定位、版本和资产引用，不存大幅影像或模型权重。正式文件登记版本清单。

`MAP_DATABASE_URL` 可覆盖数据库地址，迁移、启动和备份必须使用相同配置。SQLite 写入遵循现有事务和写锁约定，网络计算与模型推理不持有长时间数据库写锁。

独立服务仅在需要时建立，可参考根目录 [oem_service](../../../../oem_service/) 的依赖、启动和存储隔离。OEM 服务用任务文件保存远端状态，不直接读写主平台数据库；其他专题不必因此另建 SQLite，也不必使用相同 Python 版本或端口。

## 资产、版本和图层

| 入口 | 用法 |
| --- | --- |
| [资产模型](../../../../map_back/app/models/assets.py) | Asset 标识一份资产，AssetVersion 标识固定版本、文件清单、入口和范围 |
| [资产服务](../../../../map_back/app/services/assets.py)、[目录接口](../../../../map_back/app/routers/asset_catalog.py) | 登记、版本绑定、下载与引用保护；新业务引用需加入查询和删除检查 |
| [图层模型](../../../../map_back/app/models/layers.py)、[图层 Schema](../../../../map_back/app/schemas/layers.py) | Layer 绑定资产版本，保存加入、显隐、透明度和顺序；支持类型以 Schema 和渲染代码为准 |
| [layers.py](../../../../map_back/app/services/layers.py)、[layer_catalog.py](../../../../map_back/app/services/layer_catalog.py) | 图层登记和地图目录；只生成文件不会自动成为地图图层 |
| [object_index.py](../../../../map_back/app/services/object_index.py)、[rendering.py](../../../../map_back/app/services/rendering.py) | GeoJSON 空间索引和显示产物，发布前建立所需索引 |
| [scenes.py](../../../../map_back/app/services/scenes.py)、[bookmarks.py](../../../../map_back/app/services/bookmarks.py) | 场景固定资产版本，收藏可能间接保护场景，更新删除不能改写历史画面 |

发布链路：校验产物 → 资产版本及文件清单 → 索引／显示产物 → 图层版本 → 当前成果与目录。事务和文件提交参考实际服务；失败保留旧版本，清理本次未发布暂存。

### 先核对 OEM 耦合

- `Layer.group_id` 当前外键指向 OEM 的 `thematic_groups`，不是任意专题组 ID。
- 目录存在通过该关系读取任务和来源的逻辑，资产也存在 `oem_task_id` 等专用字段。
- 场景 Schema 的 `class_id` 当前限制为 `1–8`，不能直接容纳十六类等其他分类体系。

新专题使用自己的业务实体。进入公共专题树需要区分专题类型、业务归属和类别的最小公共元数据，覆盖 API、目录、管理树、场景及引用检查。普通数据的 `category` 是展示分类，不是业务来源；不要用名称或 OEM 表记录伪装归属。

## 验证与文档

- 前端 `map/tests/`：筛选相关 Node 测试；构建使用 `pnpm build`。
- 主后端 `map_back/tests/`：相关 pytest 使用临时数据库与存储。
- 独立服务参考 [OEM 测试](../../../../oem_service/tests/)，验证实际处理协议和产物。
- 更新 [功能说明](../../../../docs/功能说明.md) 与 [接口说明](../../../../docs/api_contract.md)。
- 部署分别更新 [Windows](../../../../docs/部署说明.md)、[Linux systemd](../../../../docs/Linux-systemd部署.md)、[Linux 非 systemd](../../../../docs/Linux非systemd部署.md)，各自保留直接命令和首次／更新流程。

没有新增独立服务时，不为新专题编造端口、令牌或 GPU 配置。
