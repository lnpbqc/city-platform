# 地图后端

FastAPI + SQLAlchemy + Alembic + SQLite，提供资产、图层、对象查询、场景、时序、收藏与OEM 持久识别队列。Alembic 是建表和数据库迁移入口。

- [OEM 独立服务](../oem_service/README.md)：模型、权重、HTTP 连接及任务恢复。
- [项目入口与快速启动](../README.md)
- [部署说明](../docs/部署说明.md)：环境配置、存储、备份恢复与排障。
- [开发说明](../docs/开发说明.md)：模块边界、测试和性能工具。
- [接口说明](../docs/api_contract.md)：行为约定及关键示例。
- [数据与模型说明](../docs/数据与模型说明.md)：格式、坐标、版本与上传限制。

服务启动后查看[交互接口文档](http://127.0.0.1:8000/docs)和[实时 OpenAPI](http://127.0.0.1:8000/openapi.json)。
