# Linux 非 systemd 部署

适用于 Ubuntu 容器等非 systemd 环境，使用 Supervisor 管理四项服务，通过 IP 和映射端口提供 HTTP。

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
for component in map_back oem_service; do
  test -f "$component/.env" || cp "$component/.env.example" "$component/.env"
done
test -f map/.env.local || cp map/.env.example map/.env.local
python -c "import secrets; print(secrets.token_urlsafe(32))"
nano map_back/.env oem_service/.env map/.env.local
```

将生成的同一个令牌填入两端 `OEM_SERVICE_TOKEN`，保留其他已有配置：

| 文件 | 必填项 |
| --- | --- |
| `map_back/.env` | `OEM_SERVICE_URL=http://127.0.0.1:18745`；`OEM_SERVICE_TOKEN=刚生成的令牌` |
| `oem_service/.env` | `OEM_DEVICE=cuda:0`（GPU）或 `cpu`；`OEM_SERVICE_TOKEN=同一个令牌` |
| `map/.env.local` | 选择 `VITE_BASEMAP_PROVIDER=cesium` 或 `tianditu`，填入所选平台申请的浏览器端 Token／Key |

后端和 OEM 在每次启动时自动读取各自 `.env`；迁移也读取后端 `.env`。前端在构建时读取 `.env.local`，修改后需要重新构建。默认数据目录为 `map_back/storage`；自定义数据库和存储位置写在后端 `.env` 中。[配置详情](部署运维参考.md#配置与数据)。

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

OEM 二选一。GPU 环境：

```bash
cd "$CITY_REPO/oem_service"
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python -c "import torch; assert torch.cuda.is_available(); print(torch.__version__)"
uv run --no-sync python scripts/download_models.py --model all
```

CPU 环境用下面的命令代替整个 GPU 块：

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
```

如遇到网络下载问题可考虑使用网络代理：

```bash
# 替换为windows（wsl）或者本地代理端口的
export http_proxy="http://172.31.48.1:7890"
export https_proxy="http://172.31.48.1:7890"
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

配置保存到 `~/.config/city/`，已有文件默认保留。生成器同时创建切片连接配置，已有令牌保持原样。迁移成功后继续。

### 2.5 注册并启动服务

平台需将节点 TCP 端口映射到容器的 80，并放行外层防火墙。例如节点 65001 → 容器 80，对外访问地址为 `http://节点IP:65001`。容器内不启用 UFW。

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

本路线由 Supervisor 管理 Caddy。如果安装包启动了默认 Caddy，请先停止那个实例；容器内已由其他用途占用 80 时先处理冲突。

```bash
caddy validate --config "$CITY_DEPLOY_DIR/Caddyfile" --adapter caddyfile
supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"
cd "$CITY_REPO"
bash deploy/city.sh start
```

四项都由同一个 Supervisor 管理。容器重建或实例重启后，先恢复部署环境，再执行 `supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"` 和启动命令。需自动启动时，将这两条命令配置为平台启动命令。

### 2.6 检查状态

```bash
cd "$CITY_REPO"
bash deploy/city.sh status
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
curl -fsS http://127.0.0.1:8000/api/health
```

四项服务应运行；后端和切片为 `status=ok`，切片为 `worker_alive=true`；OEM 为 `ready=true`，两种模型的 `available=true`。浏览器打开平台配置的 `http://节点IP:映射端口`，检查页面和地图。

## 3. 日常管理

新登录的服务器终端先恢复环境：

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate "$CITY_ENV_PREFIX"
cd "$CITY_REPO"
```

按需执行一行，默认全部四项：

```bash
bash deploy/city.sh start
bash deploy/city.sh status
bash deploy/city.sh logs
bash deploy/city.sh stop
bash deploy/city.sh restart
```

单项操作在末尾加 `tile`、`oem`、`backend` 或 `web`，例如 `bash deploy/city.sh restart oem`。切片和 OEM 可分别管理；启动整套应用使用默认全部操作，确保后端和网页所需服务可用。`restart` 只负责启停。

## 4. 后续更新

旧部署尚未配置统一管理入口时，先完成[旧部署接入](部署运维参考.md#旧部署接入)，再执行本节。

以下步骤按顺序执行；任一步失败，处理成功后再继续。

### 4.1 恢复环境、停止应用、备份

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate "$CITY_ENV_PREFIX"
cd "$CITY_REPO"
bash deploy/city.sh stop
python deploy/configure.py backup
```

备份命令输出完整备份目录；包含配置、当前代码版本、后端存储、切片工作目录及 OEM 存储。自定义数据目录时按[备份与恢复](部署运维参考.md#备份与恢复)核对范围。

### 4.2 拉取代码、检查配置

```bash
git pull --ff-only
git diff ORIG_HEAD HEAD -- map_back/.env.example oem_service/.env.example map/.env.example
```

有新增必填项时，补入现有 `.env`／`.env.local`，不覆盖原文件。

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

OEM 沿用首次选择的设备。GPU 执行：

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
```

CPU 用下面这一条代替整个 GPU 块：

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
```

普通更新复用已有模型；版本要求更换模型时，重新执行首次部署的模型下载命令。

### 4.4 迁移、启动、检查

```bash
cd "$CITY_REPO/map_back"
python -m alembic upgrade head
cd "$CITY_REPO"
bash deploy/city.sh start
bash deploy/city.sh status
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
```

确认四项服务运行，后端和切片返回 `status=ok`、切片返回 `worker_alive=true`，OEM 返回 `ready=true` 且两种模型的 `available=true`。打开 `http://节点IP:映射端口` 检查地图。

更换路径或服务配置时，按[运维参考](部署运维参考.md)重新生成并加载配置；普通代码更新沿用原配置。
