# Windows 部署与更新

在 PowerShell 中执行，项目目录以 `D:\city` 为例。前端使用本机开发服务，访问 `http://127.0.0.1:5173`。

<a id="geojson-完整快照与原文件保留"></a>
持久数据与原文件保留见[运维参考](部署运维参考.md#geojson-完整快照与原文件保留)。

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
foreach ($dir in @('map_back','oem_service')) {
    if (-not (Test-Path "$dir/.env")) { Copy-Item "$dir/.env.example" "$dir/.env" }
}
if (-not (Test-Path map/.env.local)) { Copy-Item map/.env.example map/.env.local }
uv run --no-project --python 3.13 python -c "import secrets; print(secrets.token_urlsafe(32))"

```

| 文件 | 必填项 |
| --- | --- |
| `map_back/.env` | `OEM_SERVICE_URL=http://127.0.0.1:18745`；`OEM_SERVICE_TOKEN=刚生成的令牌` |
| `oem_service/.env` | `OEM_DEVICE=cuda:0`（GPU）或 `cpu`；`OEM_SERVICE_TOKEN=同一个令牌` |
| `map/.env.local` | 选择 `VITE_BASEMAP_PROVIDER=cesium` 或 `tianditu`，填入所选平台申请的浏览器端 Token／Key |

后端和 OEM 启动时读取各自 `.env`，数据库迁移读取后端 `.env`；前端启动时读取 `.env.local`。默认数据库为 `map_back/storage/catalog.db`。保留已有配置，[自定义配置见运维参考](部署运维参考.md#配置与数据)。

### 2.3 同步依赖、准备模型

```powershell
Set-Location D:\city\map_back
uv sync --locked --no-dev
Set-Location ..\map
pnpm install --frozen-lockfile
Set-Location D:\city
wsl -d Ubuntu --cd /mnt/d/city --exec bash tile_service/install.sh
```

项目放在其他位置时，将 `/mnt/d/city` 替换为对应 WSL 路径。OEM 二选一，GPU 执行：

```powershell
Set-Location D:\city\oem_service
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import torch; assert torch.cuda.is_available(); print(torch.__version__)"
uv run --no-sync python scripts/download_models.py --model all
```

CPU 用下面的命令代替整个 GPU 块：

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
```

Windows 日常运行开发服务，无需先构建；构建预览见[运维参考](部署运维参考.md#windows-构建预览)。

### 2.4 数据库迁移

```powershell
Set-Location D:\city\map_back
uv run --no-sync alembic upgrade head
```

迁移成功后继续。

### 2.5 启动并检查

```powershell
Set-Location D:\city
.\deploy\city.ps1 start
.\deploy\city.ps1 status
Invoke-RestMethod http://127.0.0.1:8000/api/health
Invoke-RestMethod http://127.0.0.1:18744/health
Invoke-RestMethod http://127.0.0.1:18745/health
```

默认按切片 → OEM → 后端 → 前端启动。四项状态应为 OK；后端和切片为 `status=ok`，切片为 `worker_alive=true`；OEM 为 `ready=true`，两种模型的 `available=true`。浏览器打开 `http://127.0.0.1:5173`。

## 3. 日常管理

在项目根目录按需执行一行，默认全部四项：

```powershell
Set-Location D:\city
.\deploy\city.ps1 start
.\deploy\city.ps1 status
.\deploy\city.ps1 logs
.\deploy\city.ps1 stop
.\deploy\city.ps1 restart
```

单项操作加 `-Service tile`、`oem`、`backend` 或 `web`，例如 `.\deploy\city.ps1 restart -Service oem`。切片和 OEM 可分别管理；启动整套应用使用默认全部操作。`restart` 先停完再启动，仅负责启停。

服务在后台运行，前后端日志和进程记录位于 `.city-run/`。旧方式启动的前后端须先在原终端按 `Ctrl+C`，再交给新入口管理。

## 4. 后续更新

以下步骤按顺序执行；任一步失败，处理成功后再继续。

### 4.1 停止应用、备份

```powershell
Set-Location D:\city
.\deploy\city.ps1 stop
.\map_back\.venv\Scripts\python.exe deploy/configure.py backup
```

备份命令输出完整备份目录；保留这个目录用于恢复。自定义数据目录时按[备份与恢复](部署运维参考.md#备份与恢复)核对范围。

### 4.2 拉取代码、检查配置

```powershell
git pull --ff-only
git diff ORIG_HEAD HEAD -- map_back/.env.example oem_service/.env.example map/.env.example
```

有新增必填项时，补入现有 `.env`／`.env.local`，不覆盖原文件。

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

OEM 沿用首次选择的设备。GPU 执行：

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
```

CPU 用下面这一条代替整个 GPU 块：

```powershell
Set-Location D:\city\oem_service
uv sync --python 3.11 --locked --no-dev
```

普通更新复用已有模型；版本要求更换模型时重新运行模型下载命令。

### 4.4 迁移、启动、检查

```powershell
Set-Location D:\city\map_back
uv run --no-sync alembic upgrade head
Set-Location D:\city
.\deploy\city.ps1 start
.\deploy\city.ps1 status
```

确认四项状态均为 OK，打开 `http://127.0.0.1:5173` 检查地图。
