# Windows 部署与更新

在 PowerShell 中执行，项目目录以 `D:\city` 为例。前端使用本机开发服务，访问 `http://127.0.0.1:5173`。

<a id="geojson-完整快照与原文件保留"></a>
后端默认保存数据到 `map_back/storage/`，上传原文件与发布成果一起保留。

本手册包含切片、OEM 遥感解译、建筑轮廓与高度、后端和前端的安装与更新。两个推理服务各用独立的 Python 3.11 环境。

## 1. 环境准备

安装 Git、Node.js 24、pnpm 10、Python 3.13 和 uv。切片服务需要 WSL Ubuntu；未安装时在管理员 PowerShell 执行，按提示重启并创建 Linux 用户：

```powershell
wsl --install -d Ubuntu
```

检查工具可用后继续：

```powershell
git --version
node --version
pnpm --version
uv --version
wsl -d Ubuntu -- uname -a
```

## 2. 首次部署

### 2.1 拉取代码

```powershell
Set-Location D:\
git clone https://github.com/lnpbqc/city-platform.git city
Set-Location D:\city
```

已有源码直接进入原项目目录，后面的 `D:\city` 相应替换。

### 2.2 创建并编辑配置

```powershell
foreach ($dir in @('map_back','oem_service','building_service')) {
    if (-not (Test-Path "$dir/.env")) { Copy-Item "$dir/.env.example" "$dir/.env" }
}
if (-not (Test-Path map/.env.local)) { Copy-Item map/.env.example map/.env.local }
uv run --no-project --python 3.13 python -c "import secrets; print(secrets.token_urlsafe(32)); print(secrets.token_urlsafe(32))"
```

命令生成两行令牌。第一行用于 OEM，第二行用于建筑服务。将每行分别填到后端和对应服务，已有成对配置可以沿用。

| 文件 | 配置 |
| --- | --- |
| `map_back/.env` | `OEM_SERVICE_URL=http://127.0.0.1:18745`，`OEM_SERVICE_TOKEN=第一行令牌` |
| `map_back/.env` | `BUILDING_SERVICE_URL=http://127.0.0.1:18746`，`BUILDING_SERVICE_TOKEN=第二行令牌` |
| `oem_service/.env` | `OEM_SERVICE_TOKEN=第一行令牌`，`OEM_DEVICE=cuda:0` 或 `cpu` |
| `building_service/.env` | `BUILDING_TOKEN=第二行令牌`，`BUILDING_DEVICE=cuda` 或 `cpu`，也可保留 `auto` |
| `map/.env.local` | 选择 `VITE_BASEMAP_PROVIDER=cesium` 或 `tianditu`，填写对应的浏览器端 Token 或 Key |

后端和两个推理服务启动时读取各自的 `.env`，系统环境变量优先。数据库迁移也读取后端配置，默认数据库为 `map_back/storage/catalog.db`。建筑服务的 `BUILDING_STORAGE=storage` 和 `BUILDING_MODEL_DIR=models` 均相对于 `building_service/`。

前端启动时读取 `.env.local`，修改后重启前端。如使用自有正射影像，将 Web Mercator TMS 的地址填入 `VITE_BUILDING_IMAGERY_URL`，例如 `/ortho/campus/`。该地址需能读取 `tilemapresource.xml` 和瓦片，跨域时需允许前端访问。直接上传 GeoTIFF 时可留空。

### 2.3 同步依赖、准备模型

```powershell
Set-Location D:\city\map_back
uv sync --locked --no-dev
Set-Location ..\map
pnpm install --frozen-lockfile
Set-Location D:\city
wsl -d Ubuntu --cd /mnt/d/city --exec bash tile_service/install.sh
```

项目放在其他位置时，将 `/mnt/d/city` 替换为对应 WSL 路径。OEM 和建筑服务按设备选择下面一组命令。使用支持 CUDA 12.8 的 NVIDIA 驱动时执行 GPU 组。两次检查应分别输出 OEM 和建筑服务各自的 `.venv` 解释器路径、PyTorch 版本和 `True`。

```powershell
Set-Location D:\city\oem_service
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install --python .venv\Scripts\python.exe "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync python scripts/download_models.py --model all
Set-Location D:\city
uv sync --project building_service --locked --no-dev --extra cuda
uv run --no-sync --project building_service python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync --project building_service python -m building_service.prepare_models
```

使用 CPU 时改为执行以下命令。

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
Set-Location D:\city
uv sync --project building_service --locked --no-dev --extra cpu
uv run --no-sync --project building_service python -m building_service.prepare_models
```

建筑服务的 CPU 和 GPU 共用以下两份权重。准备命令会校验 SHA-256，只下载缺失或校验失败的文件。新文件校验通过后直接覆盖原文件。

```text
building_service/models/
├── pix2poly-whu-epoch_499.pth
└── RS3DAda_vitl_DPT_height.pth
```

准备命令下载失败时，按[建筑模型手动下载](部署运维参考.md#建筑模型手动下载)获取两份权重并校验。

Windows 日常运行开发服务，无需提前构建。

### 2.4 数据库迁移

```powershell
Set-Location D:\city\map_back
uv run --no-sync alembic upgrade head
```

迁移至 `head` 后会创建建筑任务表（`0030_building_jobs`）。

### 2.5 启动并检查

```powershell
Set-Location D:\city
.\deploy\city.ps1 start
```

等待建筑模型加载后再检查。若提示连接失败，稍后重复下面的检查命令。

```powershell
.\deploy\city.ps1 status
Invoke-RestMethod http://127.0.0.1:8000/api/health
Invoke-RestMethod http://127.0.0.1:18744/health
Invoke-RestMethod http://127.0.0.1:18745/health
Invoke-RestMethod http://127.0.0.1:18746/health
```

默认按切片 → OEM → 建筑 → 后端 → 前端启动。五项状态应为 OK；后端和切片为 `status=ok`，切片为 `worker_alive=true`；OEM 为 `ready=true`，两种模型的 `available=true`。浏览器打开 `http://127.0.0.1:5173`。

建筑服务加载模型需要一点时间。等 `18746/health` 返回 `ready=true`，检查 `device` 是否符合预期。若 `ready=false`，查看 `error` 和建筑服务日志，检查两个权重文件、设备与驱动。若任务提示鉴权失败，核对后端的 `BUILDING_SERVICE_TOKEN` 与建筑服务的 `BUILDING_TOKEN`，再重启这两项服务。

打开「仿真推演 → 建筑轮廓与高度」。选「全自动建模」直接使用影像，或选「已有轮廓建模」，选择已入库的建筑面图层或上传 WGS84 GeoJSON，预览并定位轮廓。圈选对应的影像或上传带坐标的 8 位 RGB/RGBA GeoTIFF，有效范围不超过 4096 × 4096 原始像素。任务完成后检查二维轮廓、估高白模和 GeoJSON 下载。发布后，地图按有效模型估高显示三维白模。点选建筑可查看估高。

## 3. 日常管理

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

建筑服务、前后端日志和进程记录位于 `.city-run/`。只管理建筑服务时，按需执行一行。

```powershell
.\deploy\city.ps1 logs -Service building
.\deploy\city.ps1 restart -Service building
.\deploy\city.ps1 stop -Service building
```

### 基础启动

前台运行的后端、前端和建筑服务各用一个 PowerShell 窗口，在对应窗口按 `Ctrl+C` 停止。OEM 和切片服务通过独立脚本在后台运行。

首次启用切片时，先启动切片服务生成连接配置。若后端已经运行，生成配置后重启后端。

#### 后端（8000）

```powershell
Set-Location D:\city\map_back
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 8000
```

#### 前端（5173）

```powershell
Set-Location D:\city\map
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

```powershell
Set-Location D:\city
.\tile_service\start.ps1
```

在项目根目录执行 `.\tile_service\start.ps1 -Stop` 可停止切片服务。

## 4. 后续更新

按顺序执行以下步骤。若曾单独运行建筑服务，先停止该进程，确保 18746 端口可用。任一步失败，处理成功后再继续。

### 4.1 停止应用

```powershell
Set-Location D:\city
.\deploy\city.ps1 stop
```

### 4.2 拉取代码、检查配置

```powershell
git pull --ff-only
git diff ORIG_HEAD HEAD -- map_back/.env.example oem_service/.env.example building_service/.env.example map/.env.example
```

首次增加建筑服务且未配置时，将 `building_service/.env.example` 复制为 `building_service/.env`。在 `map_back/.env` 添加 `BUILDING_SERVICE_URL=http://127.0.0.1:18746` 和 `BUILDING_SERVICE_TOKEN`，将同一个建筑令牌填入 `building_service/.env` 的 `BUILDING_TOKEN`。已有配置只补缺项。

### 4.3 同步依赖

```powershell
Set-Location D:\city\map_back
uv sync --locked --no-dev
Set-Location ..\map
pnpm install --frozen-lockfile
Set-Location D:\city
wsl -d Ubuntu -- bash -lc '"$HOME/.local/share/city-tile-venv/bin/pip" install -r /mnt/d/city/tile_service/requirements.txt'
```

WSL 用户目录由命令自动读取；项目不在 `D:\city` 时相应替换 `/mnt/d/city`。

沿用首次部署的设备。使用 GPU 时执行以下命令。

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install --python .venv\Scripts\python.exe "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
Set-Location D:\city
uv sync --project building_service --locked --no-dev --extra cuda
uv run --no-sync --project building_service python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync --project building_service python -m building_service.prepare_models
```

使用 CPU 时执行以下命令。

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev
Set-Location D:\city
uv sync --project building_service --locked --no-dev --extra cpu
uv run --no-sync --project building_service python -m building_service.prepare_models
```

建筑服务自动复用校验通过的权重。下载失败时，按[建筑模型手动下载](部署运维参考.md#建筑模型手动下载)处理。OEM 权重需要更新时，在 `oem_service/` 执行 `uv run --no-sync python scripts/download_models.py --model all`。

### 4.4 迁移、启动、检查

```powershell
Set-Location D:\city\map_back
uv run --no-sync alembic upgrade head
Set-Location D:\city
.\deploy\city.ps1 start
```

等待建筑模型加载后再检查。若提示连接失败，稍后重复下面的检查命令。

```powershell
.\deploy\city.ps1 status
Invoke-RestMethod http://127.0.0.1:18746/health
```

确认建筑服务返回 `ready=true` 且五项状态均为 OK，打开 `http://127.0.0.1:5173` 检查地图。
