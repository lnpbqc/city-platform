# 城市韧性 · Cesium 地图工作台

Windows 本机单用户地图工作台，支持图层与数据管理、空间查询、时间对比、OEM 遥感解译与增量专题成果。Vue 3 + Cesium 前端位于 `map/`，FastAPI + SQLite 后端位于 `map_back/`；GeoJSON 自动切片服务位于 `tile_service/`，运行在 WSL Ubuntu 中。

## 城市暴雨 · 排水方案比选

`#/simulation/drainage` 提供集中／分散与灰色／灰绿四情景模拟演示。一次上传标准 ZIP，保留校验、修复依据、运行结果和下载入口；可回放道路水面、管内流线及三维管网，并从当前结果选择热点进行地图内漫游。

界面采用浅色单侧栏和大地图：降雨、评价、图层、底图、说明在左栏切换，工具和播放条浮在地图上。支持全寿命费用、碳足迹筛查、入渗收益和增量回收期的演示评价；数值含明确假设，尚非经观测校准的水力模型或完整论文复现。

- [功能与使用说明](docs/功能说明.md#城市暴雨--排水方案比选)
- [专题输入、结果与假设](docs/排水专题说明.md)
- [两份小型示例数据包](数据导入示例/排水专题/README.md)

## 快速启动

准备 Node.js 24、pnpm、Python 3.13 和 uv。以下以项目位于 `D:\city` 为例，首次安装依赖需要联网。在两个 PowerShell 终端分别启动后端和前端。

后端：

```powershell
Set-Location D:\city\map_back
uv sync --no-dev
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
uv run --no-dev alembic upgrade head
uv run --no-dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

上传大小、解压总量和归档条目上限在 `map_back/.env` 中配置，默认值见 `.env.example`。修改后重启后端，前端自动读取生效值；系统环境变量优先。

前端：

```powershell
Set-Location D:\city\map
pnpm install --store-dir ..\.pnpm-store
if (-not (Test-Path -LiteralPath .env.local)) {
    Copy-Item -LiteralPath .env.example -Destination .env.local
}
# 编辑 .env.local：天地图设置 VITE_BASEMAP_PROVIDER=tianditu 并填写 VITE_TIANDITU_KEY。
# 默认使用 Cesium，填写 VITE_CESIUM_ION_TOKEN；使用本地低分辨率底图时留空。
pnpm dev --port 5173 --strictPort
```

打开[地图工作台](http://127.0.0.1:5173/)，接口见[后端文档](http://127.0.0.1:8000/docs)。首次启动和升级后执行数据库迁移；升级已有环境前按部署说明备份完整存储目录。停止服务在对应终端按 `Ctrl+C`。

## OEM 遥感解译

仿真推演入口支持地图圈选或上传影像定位、独立模型推理、原图／结果同步对比，以及发布到任务专属八类图层。任务与批次可删除，撤回批次会重建成果。“我的数据”分别以图层树和资产树管理。**首次安装按平台选择完整手册**：[Windows](docs/部署说明.md)、[Linux systemd](docs/Linux-systemd部署.md)、[Linux 非 systemd](docs/Linux非systemd部署.md)。

首次安装并配置 OEM 后，日常在项目根目录启动独立服务，再照常启动前后端：

```powershell
Set-Location D:\city
.\oem_service\start.ps1
Invoke-RestMethod http://127.0.0.1:18745/health
```

`ready` 应为 `true`；GPU 部署的 `device` 应为 `cuda:0`。停止服务：`.\oem_service\start.ps1 -Stop`。

## GeoJSON 自动切片

启用自动切片需再启动一个 **WSL Linux 服务**。Windows 的 `start.ps1` 负责调用 WSL，与 Linux 的 `start.sh` 是同一个服务的两种启动入口。

首次使用需安装 WSL Ubuntu，并在 Ubuntu 终端安装一次切片依赖：

```bash
cd /mnt/d/city
bash tile_service/install.sh
```

日常在 Windows PowerShell 中启动切片服务，再照常启动上述前后端：

```powershell
Set-Location D:\city
.\tile_service\start.ps1
```

停止切片服务时运行 `.\tile_service\start.ps1 -Stop`。

首次启动自动生成 `map_back/storage/tile-service.json`，包含切片地址、后端地址和随机令牌，已有配置不覆盖。默认切片地址为 `http://127.0.0.1:18744`，后端为 `http://127.0.0.1:8000`。直接在 Linux 启动、手动生成令牌或修改地址，见[切片服务使用说明](tile_service/README.md#连接配置与直接在-linux-启动)。

道路通过等级筛选控制密度，保留原有弯曲走向，默认显示到第 2 级。新版 `geojson-v2` 禁止道路主动简化和超预算降到粗瓦片，必要时改用保真视野接口。升级后重启切片服务、后端并刷新网页，旧产物自动重建，无需重新上传，原文件七天计时不重置。

## 文档

| 说明 | 内容 |
| --- | --- |
| [文档导航](docs/README.md) | 按任务选择阅读入口 |
| [功能说明](docs/功能说明.md) | 地图、数据管理、查询、时间轴、仿真、回放与收藏 |
| [开发说明](docs/开发说明.md) | 结构、模块职责、测试和核心验证 |
| [部署说明](docs/部署说明.md) | Windows 首次部署、四项服务管理和分步更新 |
| [Linux systemd 部署](docs/Linux-systemd部署.md) | 首次部署、HTTPS、四项服务管理和分步更新 |
| [Linux 非 systemd 部署](docs/Linux非systemd部署.md) | 首次部署、Supervisor、IP 访问和分步更新 |
| [部署运维参考](docs/部署运维参考.md) | 配置调整、旧部署接入、备份恢复和排障 |
| [切片服务使用说明](tile_service/README.md) | WSL 切片服务启停、地址、令牌及存储位置 |
| [接口说明](docs/api_contract.md) | API 速查、版本、并发、幂等和错误规则 |
| [数据与模型说明](docs/数据与模型说明.md) | 数据来源、坐标、上传规范、白模生成及 Max→3D Tiles 流程 |
