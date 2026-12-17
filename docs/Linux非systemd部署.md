# Linux 非 systemd 部署

适用于 Ubuntu 容器等非 systemd 环境，使用 Supervisor 管理五项服务，默认通过 IP 和映射端口提供 HTTP。

本手册包含切片、OEM 遥感解译、建筑轮廓与高度、后端和前端的安装与更新。两个推理服务各用独立的 Python 3.11 环境。

## 1. 环境准备

在服务器 Bash 中执行。需要 Ubuntu 22.04／24.04、Git、Conda，以及安装系统软件的权限。

```bash
if [ "$(id -u)" -eq 0 ] && ! command -v sudo >/dev/null 2>&1; then
  apt-get update && apt-get install -y sudo
fi
sudo apt-get update
sudo apt-get install -y ca-certificates curl git build-essential libsqlite3-dev zlib1g-dev gnupg acl nano
```

没有 Conda 时先安装；**已有 Conda 跳过此块**：

```bash
CITY_INSTALLER="Miniforge3-Linux-$(uname -m).sh"
mkdir -p "$HOME/city-downloads"
cd "$HOME/city-downloads"
curl -fLO "https://github.com/conda-forge/miniforge/releases/latest/download/$CITY_INSTALLER"
curl -fLO "https://github.com/conda-forge/miniforge/releases/latest/download/$CITY_INSTALLER.sha256"
sha256sum -c "$CITY_INSTALLER.sha256"
bash "$CITY_INSTALLER" -b -p "$HOME/miniforge3"
source "$HOME/miniforge3/etc/profile.d/conda.sh"
```

以下命令需能执行 `conda --version`。已有 Conda 但当前终端找不到命令时，先 `source 实际Conda目录/etc/profile.d/conda.sh`。

## 2. 首次部署

### 2.1 拉取代码、准备项目环境

```bash
cd "$HOME"
git clone https://github.com/lnpbqc/city-platform.git city
cd "$HOME/city"
export CITY_REPO="$(pwd -P)"
conda create -y -n city --override-channels -c conda-forge python=3.13 nodejs=24 pip uv
conda activate city
npm install --global pnpm@10
export CITY_USER="$(id -un)"
export CITY_USER_HOME="$HOME"
export CITY_CONDA_BASE="$(conda info --base)"
export CITY_ENV_PREFIX="$CONDA_PREFIX"
export CITY_DEPLOY_DIR="$HOME/.config/city"
export CITY_TILE_DATA="$HOME/.local/share/city-tile"
mkdir -p "$CITY_DEPLOY_DIR"
chmod 700 "$CITY_DEPLOY_DIR"
```

已有源码时直接进入原项目目录，从 `export CITY_REPO` 开始；已有 `city` 环境时用 `conda activate city` 代替创建命令。

### 2.2 创建并编辑配置

```bash
cd "$CITY_REPO"
for component in map_back oem_service building_service; do
  test -f "$component/.env" || cp "$component/.env.example" "$component/.env"
done
test -f map/.env.local || cp map/.env.example map/.env.local
python -c "import secrets; print(secrets.token_urlsafe(32)); print(secrets.token_urlsafe(32))"
nano map_back/.env oem_service/.env building_service/.env map/.env.local
```

命令生成两行令牌。第一行用于 OEM，第二行用于建筑服务。将每行分别填到后端和对应服务，已有成对配置可以沿用。

| 文件 | 配置 |
| --- | --- |
| `map_back/.env` | `OEM_SERVICE_URL=http://127.0.0.1:18745`，`OEM_SERVICE_TOKEN=fybpWfGWD6W64lZk5od9XvKQHFK7cqd6BQVq7bvsrHE 第一行令牌` |
| `map_back/.env` | `BUILDING_SERVICE_URL=http://127.0.0.1:18746`，`BUILDING_SERVICE_TOKEN=Bj4FH8SeBlf6AHNK5L3AZtSsc2H-Fu-oyByGOSGIS3U 第二行令牌` |
| `oem_service/.env` | `OEM_SERVICE_TOKEN=第一行令牌`，`OEM_DEVICE=cuda:0` 或 `cpu` |
| `building_service/.env` | `BUILDING_TOKEN=第二行令牌`，`BUILDING_DEVICE=cuda` 或 `cpu`，也可保留 `auto` |
| `map/.env.local` | 选择 `VITE_BASEMAP_PROVIDER=cesium` 或 `tianditu`，填写对应的浏览器端 Token 或 Key |

后端和两个推理服务启动时读取各自的 `.env`，系统环境变量优先。数据库迁移也读取后端配置，默认数据库为 `map_back/storage/catalog.db`。建筑服务的 `BUILDING_STORAGE=storage` 和 `BUILDING_MODEL_DIR=models` 均相对于 `building_service/`。

前端构建时读取 `.env.local`，修改后重新构建。如使用自有正射影像，将 Web Mercator TMS 的地址填入 `VITE_BUILDING_IMAGERY_URL`，例如 `/ortho/campus/`。该地址需能读取 `tilemapresource.xml` 和瓦片，跨域时需允许前端访问。直接上传 GeoTIFF 时可留空。

### 2.3 同步依赖、准备模型、构建

```bash
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
```

安装固定版本切片工具：

```bash
CITY_TIP_SOURCE="$HOME/.local/src/city-tippecanoe-2.79.0"
mkdir -p "$(dirname "$CITY_TIP_SOURCE")"
test -d "$CITY_TIP_SOURCE/.git" || git clone --depth 1 --branch 2.79.0 https://github.com/felt/tippecanoe.git "$CITY_TIP_SOURCE"
test "$(git -C "$CITY_TIP_SOURCE" rev-parse HEAD)" = 68ab8dcc229f95b8b25877697d5e8d66783af503
make -C "$CITY_TIP_SOURCE" -j2
install -m 755 "$CITY_TIP_SOURCE/tippecanoe" "$CITY_ENV_PREFIX/bin/tippecanoe"
install -m 755 "$CITY_TIP_SOURCE/tippecanoe-decode" "$CITY_ENV_PREFIX/bin/tippecanoe-decode"
```

OEM 和建筑服务按设备选择下面一组命令。使用支持 CUDA 12.8 的 NVIDIA 驱动时执行 GPU 组。两次检查应分别输出 OEM 和建筑服务各自的 `.venv` 解释器路径、PyTorch 版本和 `True`。

```bash
cd "$CITY_REPO/oem_service"
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install --python .venv/bin/python "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync python scripts/download_models.py --model all
cd "$CITY_REPO"
uv sync --project building_service --locked --no-dev --extra cuda
uv run --no-sync --project building_service python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync --project building_service python -m building_service.prepare_models
```

使用 CPU 时改为执行以下命令。

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
cd "$CITY_REPO"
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

下载依赖或权重需要代理时，将下面的示例地址改为可达的代理地址，再重试下载命令。

```bash
export http_proxy="http://172.31.48.1:7890"
export https_proxy="http://172.31.48.1:7890"
export no_proxy="127.0.0.1,localhost,${no_proxy:-}"
```

构建前端：

```bash
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
pnpm build
```

### 2.4 生成部署配置、迁移数据库

```bash
python -m pip install supervisor==4.3.0
cd "$CITY_REPO"
python deploy/configure.py supervisor
source "$CITY_DEPLOY_DIR/deploy.env"
cd "$CITY_REPO/map_back"
python -m alembic upgrade head
```

配置保存到 `~/.config/city/`，已有文件默认保留。生成器同时创建切片连接配置，已有令牌保持原样。迁移至 `head` 后会创建建筑任务表（`0030_building_jobs`）。

### 2.5 注册并启动服务

平台需将节点 TCP 端口映射到容器的 80，并放行外层防火墙。例如节点 65001 → 容器 80，对外访问地址为 `http://节点IP:65001`。容器内不启用 UFW。

使用域名提供 HTTPS 时，按 [Caddy 开启公网 HTTPS](部署运维参考.md#caddy-开启公网-https) 设置公网 80／443 映射，再把 `$CITY_DEPLOY_DIR/Caddyfile` 的站点地址改为域名。

安装 Caddy：

```bash
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o "$CITY_DEPLOY_DIR/caddy-signing-key.asc"
sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg "$CITY_DEPLOY_DIR/caddy-signing-key.asc"
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt -o "$CITY_DEPLOY_DIR/caddy-stable.list"
sudo install -m 644 "$CITY_DEPLOY_DIR/caddy-stable.list" /etc/apt/sources.list.d/caddy-stable.list
sudo chmod a+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
sudo apt-get update
sudo apt-get install -y caddy
```

Caddy 使用当前用户运行，需有绑定 80 端口的权限。root 可直接运行；普通用户请管理员授权：

```bash
sudo apt-get install -y libcap2-bin
sudo setcap cap_net_bind_service=+ep /usr/bin/caddy
```

本路线由 Supervisor 管理 Caddy。以下命令校验配置并启动服务：

```bash
caddy validate --config "$CITY_DEPLOY_DIR/Caddyfile" --adapter caddyfile
supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"
cd "$CITY_REPO"
bash deploy/city.sh start
```

五项都由同一个 Supervisor 管理。容器重建或实例重启后，先恢复部署环境，再执行 `supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"` 和启动命令。需自动启动时，将这两条命令配置为平台启动命令。

### 2.6 检查状态

```bash
cd "$CITY_REPO"
bash deploy/city.sh status
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18744/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18745/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18746/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:8000/api/health
```

五项服务应运行；后端和切片为 `status=ok`，切片为 `worker_alive=true`；OEM 为 `ready=true`，两种模型的 `available=true`。浏览器打开平台配置的 `http://节点IP:映射端口`，检查页面和地图。

建筑服务加载模型需要一点时间。等 `18746/health` 返回 `ready=true`，检查 `device` 是否符合预期。若 `ready=false`，查看 `error` 和建筑服务日志，检查两个权重文件、设备与驱动。若任务提示鉴权失败，核对后端的 `BUILDING_SERVICE_TOKEN` 与建筑服务的 `BUILDING_TOKEN`，再重启这两项服务。

打开「仿真推演 → 建筑轮廓与高度」。选「全自动建模」直接使用影像，或选「已有轮廓建模」，选择已入库的建筑面图层或上传 WGS84 GeoJSON，预览并定位轮廓。圈选对应的影像或上传带坐标的 8 位 RGB/RGBA GeoTIFF，有效范围不超过 4096 × 4096 原始像素。任务完成后检查二维轮廓、估高白模和 GeoJSON 下载。发布后，地图按有效模型估高显示三维白模。点选建筑可查看估高。

## 3. 日常管理

新登录的服务器终端先恢复环境：

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate "$CITY_ENV_PREFIX"
cd "$CITY_REPO"
```

按需执行一行，默认全部五项：

```bash
bash deploy/city.sh start
bash deploy/city.sh status
bash deploy/city.sh logs
bash deploy/city.sh stop
bash deploy/city.sh restart
```

单项操作在末尾加 `tile`、`oem`、`building`、`backend` 或 `web`，例如 `bash deploy/city.sh restart oem`。`restart` 只负责启停。

## 4. 后续更新

按顺序执行以下步骤。

### 4.1 恢复环境、停止应用

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate "$CITY_ENV_PREFIX"
cd "$CITY_REPO"
bash deploy/city.sh stop
```

### 4.2 拉取代码、检查配置

```bash
git pull --ff-only
git diff ORIG_HEAD HEAD -- map_back/.env.example oem_service/.env.example building_service/.env.example map/.env.example
```

首次增加建筑服务且未配置时，将 `building_service/.env.example` 复制为 `building_service/.env`。在 `map_back/.env` 添加 `BUILDING_SERVICE_URL=http://127.0.0.1:18746` 和 `BUILDING_SERVICE_TOKEN`，将同一个建筑令牌填入 `building_service/.env` 的 `BUILDING_TOKEN`。已有配置只补缺项。

### 4.3 同步依赖、构建

```bash
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
pnpm build
```

沿用首次部署的设备。使用 GPU 时执行以下命令。

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install --python .venv/bin/python "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
cd "$CITY_REPO"
uv sync --project building_service --locked --no-dev --extra cuda
uv run --no-sync --project building_service python -c "import sys, torch; print(sys.executable, torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()"
uv run --no-sync --project building_service python -m building_service.prepare_models
```

使用 CPU 时执行以下命令。

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
cd "$CITY_REPO"
uv sync --project building_service --locked --no-dev --extra cpu
uv run --no-sync --project building_service python -m building_service.prepare_models
```

建筑服务自动复用校验通过的权重。下载失败时，按[建筑模型手动下载](部署运维参考.md#建筑模型手动下载)处理。OEM 权重需要更新时，在 `oem_service/` 执行 `uv run --no-sync python scripts/download_models.py --model all`。

### 4.4 迁移、启动、检查

首次接入建筑服务时，以下命令会重新生成部署配置并加载新增服务。后续更新沿用已注册的配置。

```bash
cd "$CITY_REPO"
if ! grep -Fq '[program:city-building]' "$CITY_DEPLOY_DIR/supervisord.conf"; then
  python deploy/configure.py supervisor --replace
  supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" reread
  supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" update
fi
cd "$CITY_REPO/map_back"
python -m alembic upgrade head
cd "$CITY_REPO"
bash deploy/city.sh start
bash deploy/city.sh status
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:8000/api/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18744/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18745/health
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused http://127.0.0.1:18746/health
```

确认五项服务运行，后端和切片返回 `status=ok`、切片返回 `worker_alive=true`，OEM 返回 `ready=true` 且两种模型的 `available=true`，建筑服务返回 `ready=true`。打开 `http://节点IP:映射端口` 检查地图。
