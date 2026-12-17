# 城市韧性 · Cesium 地图工作台

Windows 本机单用户地图工作台，支持图层与数据管理、空间查询、时间对比、OEM 遥感解译与增量专题成果。Vue 3 + Cesium 前端位于 `map/`，FastAPI + SQLite 后端位于 `map_back/`；GeoJSON 自动切片服务位于 `tile_service/`，运行在 WSL Ubuntu 中。

## 快速启动

首次安装按平台选择 [Windows](docs/windows部署说明.md)、[Linux systemd](docs/Linux-systemd部署.md)、[Linux 非 systemd](docs/Linux非systemd部署.md)。

### CLI 后台启动

完成所选服务的安装和配置后，在一个 PowerShell 窗口操作。若服务已在前台运行，先按 `Ctrl+C` 停止要交给 CLI 管理的进程。

先执行 `Set-Location D:\city`，再按需要选择一行。省略 `-Service` 会管理全部五项，包括需要 WSL Ubuntu 的切片服务。

| 服务 | 启动 | 检查状态 |
| --- | --- | --- |
| 仅前后端 | `.\deploy\city.ps1 start -Service backend,web` | `.\deploy\city.ps1 status -Service backend,web` |
| 前后端、OEM、建筑 | `.\deploy\city.ps1 start -Service backend,web,oem,building` | `.\deploy\city.ps1 status -Service backend,web,oem,building` |
| 全部五项 | `.\deploy\city.ps1 start` | `.\deploy\city.ps1 status` |
| 前端 | `.\deploy\city.ps1 start -Service web` | `.\deploy\city.ps1 status -Service web` |
| 后端 | `.\deploy\city.ps1 start -Service backend` | `.\deploy\city.ps1 status -Service backend` |
| OEM 遥感解译 | `.\deploy\city.ps1 start -Service oem` | `.\deploy\city.ps1 status -Service oem` |
| 建筑识别 | `.\deploy\city.ps1 start -Service building` | `.\deploy\city.ps1 status -Service building` |
| 切片 | `.\deploy\city.ps1 start -Service tile` | `.\deploy\city.ps1 status -Service tile` |

`start` 启动进程后就会返回。模型加载期间若 `status` 提示连接失败，稍后再检查。将 `start` 换成 `logs`、`restart` 或 `stop` 可查看日志、重启或停止所选服务。

例如，同时停止前后端、OEM 和建筑服务。

```powershell
.\deploy\city.ps1 stop -Service backend,web,oem,building
```

### 基础启动

准备 Node.js 24、pnpm、Python 3.13 和 uv。首次安装依赖需要联网。

前台运行的后端、前端和建筑服务各用一个 PowerShell 窗口，在对应窗口按 `Ctrl+C` 停止。OEM 和切片服务通过独立脚本在后台运行。

首次启用切片时，先启动切片服务生成连接配置。若后端已经运行，生成配置后重启后端。

#### 后端（8000）

```powershell
Set-Location D:\city\map_back
uv sync --no-dev
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
uv run --no-dev alembic upgrade head
uv run --no-dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### 前端（5173）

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

#### OEM 遥感解译（18745）

```powershell
Set-Location D:\city
.\oem_service\start.ps1
Invoke-RestMethod http://127.0.0.1:18745/health
```

等模型就绪后，`ready` 应为 `true`，GPU 部署的 `device` 应为 `cuda:0`。在项目根目录执行 `.\oem_service\start.ps1 -Stop` 可停止服务。

#### 建筑识别（18746）

```powershell
Set-Location D:\city
uv run --no-sync --project building_service python -m uvicorn building_service.api:app --host 127.0.0.1 --port 18746 --workers 1
```

#### GeoJSON 切片（18744）

**首次使用**时，在 WSL Ubuntu 终端安装切片依赖。

```bash
cd /mnt/d/city
bash tile_service/install.sh
```

安装完成后，在 Windows PowerShell 中启动。

```powershell
Set-Location D:\city
.\tile_service\start.ps1
```

在项目根目录执行 `.\tile_service\start.ps1 -Stop` 可停止切片服务。

#### 访问与配置

打开[地图工作台](http://127.0.0.1:5173/)，接口见[后端文档](http://127.0.0.1:8000/docs)。首次部署或升级时，在启动后端前执行数据库迁移。

上传大小、解压总量和归档条目上限在 `map_back/.env` 中配置，默认值见 `.env.example`。修改后重启后端，前端自动读取生效值；系统环境变量优先。

## OEM 遥感解译

仿真推演入口支持地图圈选或上传影像定位、独立模型推理、原图／结果同步对比，以及发布到任务专属八类图层。任务与批次可删除，撤回批次会重建成果。“我的数据”分别以图层树和资产树管理。

## 建筑轮廓与高度

在「仿真推演 → 建筑轮廓与高度」选择「全自动建模」，从影像提取建筑轮廓并估高。已有建筑边界时，选择「已有轮廓建模」，选取 GeoJSON 图层或上传轮廓文件，再圈选或上传对应影像。两种模式都可预览白模、下载 GeoJSON 或发布图层。

页面顶部可切换「建筑建模／高度热图」。「高度热图」支持地图圈选、上传影像或复用已有成功估高任务，按邻域平均建筑离地高度显示连续色块，提供米制图例和不透明度调整。缺少有效估高的区域透明，同一任务切换展示方式不会重复推理。发布后的热图保存在图层目录中，删除原识别任务不影响已发布成果。

## 城市暴雨 · 排水方案比选

启动平台前后端后，从「仿真推演」进入排水专题。上传标准 ZIP 后可查看数据校验和修复记录，计算集中／分散与灰色／灰绿四种情景，并查看三维回放、热点漫游和全寿命评价。计算与评价使用演示假设。

- [专题操作](docs/功能说明.md#城市暴雨--排水方案比选)
- [数据格式、结果与假设](docs/排水专题说明.md)
- [台北信义和珠江新城示例](数据导入示例/排水专题/README.md)

## GeoJSON 自动切片

切片服务运行在 WSL Ubuntu 中。Windows 的 `start.ps1` 负责调用 WSL，与 Linux 的 `start.sh` 是同一个服务的两种启动入口。

首次启动自动生成 `map_back/storage/tile-service.json`，包含切片地址、后端地址和随机令牌，已有配置不覆盖。默认切片地址为 `http://127.0.0.1:18744`，后端为 `http://127.0.0.1:8000`。直接在 Linux 启动、手动生成令牌或修改地址，见[切片服务使用说明](tile_service/README.md#连接配置与直接在-linux-启动)。

道路通过等级筛选控制密度，保留原有弯曲走向，默认显示到第 2 级。新版 `geojson-v2` 禁止道路主动简化和超预算降到粗瓦片，必要时改用保真视野接口。升级后重启切片服务、后端并刷新网页，旧产物自动重建，无需重新上传，原文件七天计时不重置。

## 文档

| 说明 | 内容 |
| --- | --- |
| [文档导航](docs/README.md) | 按任务选择阅读入口 |
| [功能说明](docs/功能说明.md) | 地图、数据管理、查询、时间轴、仿真、回放与收藏 |
| [开发说明](docs/开发说明.md) | 结构、模块职责、测试和核心验证 |
| [部署说明](docs/windows部署说明.md) | Windows 首次部署、五项服务管理和分步更新 |
| [Linux systemd 部署](docs/Linux-systemd部署.md) | 首次部署、HTTPS、五项服务管理和分步更新 |
| [Linux 非 systemd 部署](docs/Linux非systemd部署.md) | 首次部署、Supervisor、IP 访问和分步更新 |
| [部署运维参考](docs/部署运维参考.md) | 配置调整、旧部署接入、备份恢复和排障 |
| [切片服务使用说明](tile_service/README.md) | WSL 切片服务启停、地址、令牌及存储位置 |
| [接口说明](docs/api_contract.md) | API 速查、版本、并发、幂等和错误规则 |
| [数据与模型说明](docs/数据与模型说明.md) | 数据来源、坐标、上传规范、白模生成及 Max→3D Tiles 流程 |
