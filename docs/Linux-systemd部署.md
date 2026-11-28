# Linux systemd 部署手册

适用于 Ubuntu 22.04／24.04，使用 systemd 管理服务。

全新机器从第 1 节依次执行，变量在使用前定义。已有部署直接打开文末“11. 后续更新与日常启停”，沿用原配置和 storage。

## 1. 登录服务器，准备基础工具

**执行位置：本机终端。** 将用户名和 IP 替换为实际值；SSH 不是 22 端口时加 `-p 实际端口`。

```bash
ssh 你的用户名@服务器公网IP
```

**以下命令均在服务器 Bash 中执行，使用刚登录的用户。** 带 `sudo` 的命令用于配置系统，安装应用依赖不加 `sudo`。当前登录用户若为 root，也沿用该用户。

```bash
if [ "$(id -u)" -eq 0 ] && ! command -v sudo >/dev/null 2>&1; then
  apt-get update
  apt-get install -y sudo
fi
whoami
printf '用户目录：%s\n' "$HOME"
cat /etc/os-release
uname -m
sudo -v
sudo ss -lntp
df -h
free -h
```

确认 Ubuntu 为 22.04 或 24.04、架构为 `x86_64` 或 `aarch64`，且 `sudo -v` 成功。

80、443 将供 Caddy 使用，8000 供后端使用，18744 供切片服务使用，18745 供 OEM 推理使用。若已有进程占用，先查清用途，再停止对应服务。磁盘同时承载上传文件、数据库、索引、切片暂存和构建产物，按实际数据量安排空间。

```bash
sudo apt-get update
sudo apt-get install -y sudo ca-certificates curl git build-essential \
  libsqlite3-dev zlib1g-dev ufw acl dnsutils gnupg nano \
  debian-keyring debian-archive-keyring apt-transport-https
```

## 2. 拉取源码并定义项目目录

默认将项目放在当前用户的 `~/city`。已有源码时直接进入原项目根目录，跳过克隆。

```bash
cd "$HOME"
git clone https://github.com/lnpbqc/city-platform.git city
cd "$HOME/city"
```

也可以把完整项目上传到服务器。保留同级的 `map/`、`map_back/` 和 `tile_service/`，包括 `map/public/samples/`、依赖锁文件和数据库迁移文件。不复制 Windows 的 `.venv/`、`node_modules/`。迁移已有数据时，先在原机器停止后端与切片服务，将完整 `storage/` 复制到当前源码的 `map_back/storage/`，再继续第 5 节。

**执行位置：项目根目录。** 记录实际路径，目录中有空格也可使用后面的命令。

```bash
export CITY_REPO="$(pwd -P)"
export CITY_USER="$(id -un)"
export CITY_USER_HOME="$HOME"
test -f "$CITY_REPO/map/package.json"
test -f "$CITY_REPO/map_back/uv.lock"
test -f "$CITY_REPO/tile_service/service.py"
printf '用户：%s\n项目：%s\n' "$CITY_USER" "$CITY_REPO"
```

三个 `test` 均应成功退出且无输出。后续配置使用这里记录的路径。

## 3. 安装或复用 Conda

### 3.1 首次安装 Miniforge

**执行位置：服务器，当前用户。** **已有可用 Conda 的跳至 3.2**。安装文件下载到临时目录，Conda 安装到当前用户的 `~/miniforge3`。

```bash
CITY_DOWNLOAD_DIR="$(mktemp -d)"
CITY_INSTALLER="Miniforge3-Linux-$(uname -m).sh"
curl -fL "https://github.com/conda-forge/miniforge/releases/latest/download/$CITY_INSTALLER" \
  -o "$CITY_DOWNLOAD_DIR/$CITY_INSTALLER"
curl -fL "https://github.com/conda-forge/miniforge/releases/latest/download/$CITY_INSTALLER.sha256" \
  -o "$CITY_DOWNLOAD_DIR/$CITY_INSTALLER.sha256"
(cd "$CITY_DOWNLOAD_DIR" && sha256sum -c "$CITY_INSTALLER.sha256")
```

校验输出 `OK` 后安装；下载或校验失败时重新下载这两个文件。

```bash
bash "$CITY_DOWNLOAD_DIR/$CITY_INSTALLER" -b -p "$HOME/miniforge3"
source "$HOME/miniforge3/etc/profile.d/conda.sh"
conda init bash
conda --version
```

安装步骤依据 [Miniforge 官方说明](https://github.com/conda-forge/miniforge)。不要在已存在的安装目录上重复运行安装器。

### 3.2 创建项目环境

已有 Conda 的用户先确保 `conda --version` 能执行。若提示需要初始化，在当前终端执行 `source "实际Conda安装目录/etc/profile.d/conda.sh"`，再运行 `conda init bash`。

```bash
conda create -y -n city --override-channels -c conda-forge \
  python=3.13 nodejs=24 pip uv
conda activate city
npm install --global pnpm@10
python --version
node --version
pnpm --version
python -c 'import sys; print(sys.executable)'
```

若 `city` 环境已经由本手册创建，直接激活。预期 Python 为 3.13、Node.js 为 24、pnpm 为 10，Python 路径位于该 Conda 环境。

<details>
<summary>仅安装 pnpm 出现 DNS 错误时查看</summary>

若在安装`pnpm`时出现：

```bash
#$ npm install --global pnpm@10
npm error code EAI_AGAIN
npm error syscall getaddrinfo
npm error errno EAI_AGAIN
npm error request to https://registry.npmjs.org/pnpm failed, reason: getaddrinfo EAI_AGAIN registry.npmjs.org
npm error A complete log of this run can be found in: /root/.npm/_logs/2026-11-20T05_48_12_836Z-debug-0.log
```

需要添加国内镜像：

```bash
npm config set registry https://registry.npmmirror.com
```

以及在`/etc/resolv.conf`，添加或修改 `nameserver` 行，例如：

```bash
nameserver 223.5.5.5
nameserver 119.29.29.29
nameserver 8.8.8.8
nameserver 1.1.1.1
```

或者写IP映射:

```bash
 echo "222.217.94.75 registry.npmmirror.com" >> /etc/hosts
 echo "42.101.76.232 cdn.npmmirror.com" >> /etc/hosts
 getent hosts registry.npmmirror.com   # 能看到 IP 就说明 hosts 生效
```

</details>

### 3.3 保存部署位置

**执行位置：项目根目录，`city` 环境已激活。** 这些变量用于生成配置，不含业务令牌。

`CITY_REPO`、用户和用户目录已在第 2 节赋值；下面从 Conda 读取实际安装路径和环境路径，再定义切片与部署配置目录。生成 `deploy.env` 后，后续登录才使用 `source` 恢复。

```bash
export CITY_CONDA_BASE="$(conda info --base)"
export CITY_ENV_PREFIX="$CONDA_PREFIX"
export CITY_TILE_DATA="$CITY_USER_HOME/.local/share/city-tile"
export CITY_DEPLOY_DIR="$CITY_USER_HOME/.config/city"
mkdir -p "$CITY_DEPLOY_DIR"
chmod 700 "$CITY_DEPLOY_DIR"
python - <<'PY'
import os
from pathlib import Path
import shlex

names = ('CITY_REPO', 'CITY_USER', 'CITY_USER_HOME', 'CITY_CONDA_BASE',
         'CITY_ENV_PREFIX', 'CITY_TILE_DATA', 'CITY_DEPLOY_DIR')
target = Path(os.environ['CITY_DEPLOY_DIR']) / 'deploy.env'
target.write_text(''.join(f'export {name}={shlex.quote(os.environ[name])}\n'
                          for name in names), encoding='utf-8')
target.chmod(0o600)
print(f'部署位置已保存：{target}')
PY
```

<details>
<summary>以后重新登录：恢复已保存的环境</summary>

**以后重新登录服务器，先执行下面四行即可恢复操作环境：**

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate city
cd "$CITY_REPO"
```

</details>

**源码或 Conda 路径变化后，重新记录位置并生成服务、网站配置。**

## 4. 安装应用与切片依赖

### 4.1 后端与切片 Python 依赖

**执行位置：服务器，`city` 环境已激活。** 从现有锁文件导出依赖，直接安装进 Conda。`uv export` 使用 `--locked` 检查锁文件与项目声明一致，不创建 `.venv`。

```bash
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes \
  --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" \
  -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
```

预期输出 `No broken requirements found.`。锁文件不一致时，获取相互匹配的 `pyproject.toml` 与 `uv.lock`。参数见 [uv 官方命令说明](https://docs.astral.sh/uv/reference/cli/#uv-export)。

### 4.2 编译固定版本 tippecanoe

**执行位置：服务器，`city` 环境。** 按 `tile_service/install.sh` 的固定版本编译，将两个工具安装到 Conda 的 `bin/`；无需再运行 `install.sh`。

```bash
CITY_TIP_SOURCE="$CITY_USER_HOME/.local/src/city-tippecanoe-2.79.0"
mkdir -p "$(dirname "$CITY_TIP_SOURCE")"
if [ ! -d "$CITY_TIP_SOURCE/.git" ]; then
  git clone --depth 1 --branch 2.79.0 \
    https://github.com/felt/tippecanoe.git "$CITY_TIP_SOURCE"
fi
test "$(git -C "$CITY_TIP_SOURCE" rev-parse HEAD)" = \
  '68ab8dcc229f95b8b25877697d5e8d66783af503'
```

最后一个命令退出码为 0 后继续：

```bash
make -C "$CITY_TIP_SOURCE" -j2
install -m 755 "$CITY_TIP_SOURCE/tippecanoe" "$CITY_ENV_PREFIX/bin/tippecanoe"
install -m 755 "$CITY_TIP_SOURCE/tippecanoe-decode" "$CITY_ENV_PREFIX/bin/tippecanoe-decode"
"$CITY_ENV_PREFIX/bin/tippecanoe" --version
```

预期版本为 `2.79.0`。服务还需要同目录的 `tippecanoe-decode`，两个文件都要保留。

## 5. 配置存储、令牌与数据库

**执行位置：服务器，项目环境已恢复。** 后端使用项目内 `map_back/storage/`；切片队列、临时文件存放在当前用户的独立目录，两端不共用 SQLite。

```bash
export MAP_STORAGE_DIR="$CITY_REPO/map_back/storage"
export CITY_TILE_CONFIG="$MAP_STORAGE_DIR/tile-service.json"
export CITY_TILE_PYTHON="$CITY_ENV_PREFIX/bin/python"
export CITY_TILE_TIPPECANOE="$CITY_ENV_PREFIX/bin/tippecanoe"
unset MAP_DATABASE_URL CITY_TILE_SERVICE_URL CITY_TILE_TOKEN CITY_TILE_BACKEND_ORIGIN
mkdir -p "$MAP_STORAGE_DIR" "$CITY_TILE_DATA"
chmod 700 "$CITY_TILE_DATA"
python - <<'PY'
import json
import os
from pathlib import Path
import secrets

path = Path(os.environ['CITY_TILE_CONFIG'])
if not path.exists():
    config = {'url': 'http://127.0.0.1:18744',
              'backend': 'http://127.0.0.1:8000', 'token': secrets.token_hex(32)}
    with path.open('x', encoding='utf-8') as stream:
        json.dump(config, stream, indent=2)
config = json.loads(path.read_text(encoding='utf-8'))
assert config['url'] == 'http://127.0.0.1:18744', '请修正已有配置中的 url'
assert config['backend'] == 'http://127.0.0.1:8000', '请修正已有配置中的 backend'
assert len(config['token']) >= 24, '已有令牌长度不足'
path.chmod(0o600)
print('切片连接配置检查通过，未输出令牌')
PY
```

已有配置保留令牌。若含原 Windows/WSL 地址，用 `nano "$CITY_TILE_CONFIG"` 将 `url`、`backend` 改为上面的回环地址，再检查。两端共用此配置，令牌不写入前端或命令参数。

清除终端配置覆盖，使手动检查与后台服务使用相同配置。迁移实例时，先将完整存储复制到 `map_back/storage/`，再执行：

```bash
cd "$CITY_REPO/map_back"
python -m alembic upgrade head
```

迁移成功后继续；后台服务将显式配置存储位置。

### 5.1 安装 OEM 推理服务

OEM 使用独立 Python 3.11 环境。默认运行 GPU 段；使用 CPU 时改运行后面的 CPU 段，随后继续配置连接。

**GPU：** 宿主机或容器内的 `nvidia-smi` 应能列出显卡。

```bash
cd "$CITY_REPO/oem_service"
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python scripts/download_models.py --model all
uv run --no-sync python -c "import torch; assert torch.cuda.is_available(); print(torch.__version__, torch.cuda.get_device_name(0))"
```

锁文件为 CPU 版 PyTorch；上述命令保留 CUDA 构建及依赖。检查时使用 `--no-sync`，后台服务使用独立环境的 Python。

**CPU 补充：** 用下面命令替代 GPU 段，并在配置中设置 `OEM_DEVICE=cpu`。

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
```

**配置连接：** 首次创建配置，已有文件保留。

```bash
test -f "$CITY_REPO/oem_service/.env" || cp "$CITY_REPO/oem_service/.env.example" "$CITY_REPO/oem_service/.env"
test -f "$CITY_REPO/map_back/.env" || cp "$CITY_REPO/map_back/.env.example" "$CITY_REPO/map_back/.env"
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

把生成的令牌填入两端配置。`map_back/.env`：

```dotenv
OEM_SERVICE_URL=http://127.0.0.1:18745
OEM_SERVICE_TOKEN=生成的同一个令牌
```

`oem_service/.env`：

```dotenv
OEM_MODEL_DIR=models
OEM_STORAGE=storage
OEM_DEVICE=cuda:0
OEM_SERVICE_TOKEN=生成的同一个令牌
```

同机监听 `127.0.0.1:18745`；分机时将推理监听地址改为 `0.0.0.0`，主后端填写推理机私网 IP，并放行两机间的 18745 端口。网页沿用原访问入口。

## 6. 构建前端，验证三个服务

### 6.1 配置底图并构建

**执行位置：服务器，`city` 环境。**

```bash
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
if [ ! -f .env.local ]; then
  cp .env.example .env.local
fi
nano .env.local
```

把示例 Key / Token 改成自己的值。初次只验证部署时可使用：

```dotenv
VITE_BASEMAP_PROVIDER=cesium
VITE_TIANDITU_KEY=ad49b32759d744369dbb6b0a1eaf6ac2
VITE_CESIUM_ION_TOKEN=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJub25jZSI6IjhLaEU5RkFEc3ljaXIyVVAiLCJqdGkiOiI0YmNkNGQ0OS0yYzNlLTRhODctYjJlMi1kYTZiZGEwZTJkNzciLCJpZCI6NTMyMjYwLCJzdWIiOiJsbnBicWMiLCJpc3MiOiJodHRwczovL2FwaS5jZXNpdW0uY29tIiwiYXVkIjoibGludXgtc2VydmVyIiwiaWF0IjoxNzk1MTU2OTgxfQ.WPOGf863SNDzxVuYpJHtkbscj936Gp7Rk_fvIAh9fYs
```

**以上token、key并不保证一定可用，需自行申请。**

按所选影像源填写自己的 Key 或 Token；凭据留空时使用本地低分辨率底图，不能用于 OEM 取图。变量如下：

| 变量 | 设置 |
| --- | --- |
| `VITE_BASEMAP_PROVIDER` | `tianditu` 或 `cesium` |
| `VITE_TIANDITU_KEY` | 天地图模式填写浏览器端 Key，并在控制台配置访问域名 |
| `VITE_CESIUM_ION_TOKEN` | Cesium 浏览器只读 Token，具体资源与域名权限见下文 |
| `VITE_TIANDITU_MAX_LEVEL` | 天地图最高瓦片层级，1～18，默认 18 |

OEM 取图沿用当前影像源的凭据，选用其中一种即可，无需专门的 OEM 取图 Key：

- **天地图：** 申请浏览器端 Key，确认可调用影像服务 `img_w/wmts`，配置实际访问域名并留有瓦片调用额度。
- **Cesium ion：** Token 开启 `assets:read`，允许访问世界影像（当前代码为资产 ID `2`）；平台启用世界地形时还需允许资产 `1`。Allowed URLs 包含实际网页地址，开发时包含本机地址。不需要上传、写入或管理权限。[Token 配置说明](https://cesium.com/learn/ion/cesium-ion-access-tokens/)
- **浏览器读取：** 瓦片必须允许跨域读取（CORS）。底图可显示后，还要实际圈选一次，确认能提取原图；读取失败会明确报错。

**影像使用授权：** 本功能会保存裁剪影像、送入 AI 分类并下载成果，Key/Token 的读取权限不代表这些用途均获授权。Cesium ion 现行条款第 2.2.4(xiii) 项限制将其服务及输出用于 AI；Bing 影像另有限制复制、存储的条款，普通只读 Token 不足以授权本流程。应先取得适用于该用途的授权。天地图此用途的授权尚未核实，需向服务方确认保存、分类和成果发布的许可范围。[Cesium 条款](https://cesium.com/legal/terms-of-service)、[Bing 条款](https://cesium.com/legal/terms-for-bing/)

这些值会进入浏览器构建产物，服务端内部令牌不放在这里。

```bash
pnpm build
test -s "$CITY_REPO/map/dist/index.html"
test -d "$CITY_REPO/map/dist/cesium/Workers"
test -d "$CITY_REPO/map/dist/cesium/Assets"
```

预期构建成功，三个文件检查通过。生产网页由 Caddy 直接提供，无需启动 Vite 开发或 preview 服务。修改 `.env.local` 后重新构建才生效。

### 6.2 首次前台检查

**第一个服务器终端：沿用第 5 节的环境，启动切片服务。**

```bash
cd "$CITY_REPO"
CITY_TILE_HOST=127.0.0.1 CITY_TILE_PORT=18744 bash tile_service/start.sh
```

**第二个服务器终端：先执行第 3.3 节的四行恢复命令，再启动后端。**

```bash
cd "$CITY_REPO/map_back"
unset MAP_DATABASE_URL CITY_TILE_SERVICE_URL CITY_TILE_TOKEN CITY_TILE_BACKEND_ORIGIN
MAP_STORAGE_DIR="$CITY_REPO/map_back/storage" \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

**第三个服务器终端：启动 OEM。**

```bash
source "$HOME/.config/city/deploy.env"
cd "$CITY_REPO/oem_service"
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18745 --workers 1
```

**第四个服务器终端：检查结果。**

```bash
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
```

后端返回 `status: ok`；切片服务返回 `status: ok`、`worker_alive: true`、`tool_version: 2.79.0`。OEM 返回 `ready: true`；GPU 的 `device` 为 `cuda:0`，CPU 为 `cpu`。检查通过后，在前三个终端分别按 `Ctrl+C`，再配置后台服务，避免端口冲突。

## 7. 配置 systemd 开机自启

**执行位置：服务器，当前登录用户。** 先恢复已保存的部署环境：

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate city
cd "$CITY_REPO"
```

生成三份服务文件，自动填入用户名和路径。后端与切片使用 Conda，OEM 使用独立虚拟环境。

```bash
python - <<'PY'
import os
from pathlib import Path

repo = Path(os.environ['CITY_REPO'])
prefix = Path(os.environ['CITY_ENV_PREFIX'])
base = Path(os.environ['CITY_CONDA_BASE'])
out = Path(os.environ['CITY_DEPLOY_DIR'])

def quote(value):
    value = str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
    return '"' + value + '"'

def command(args):
    return ' '.join(quote(str(arg).replace('$', '$$')) for arg in args)

common = {
    'HOME': os.environ['CITY_USER_HOME'],
    'PYTHONUNBUFFERED': '1',
    'MAP_STORAGE_DIR': str(repo / 'map_back/storage'),
    'CITY_TILE_CONFIG': str(repo / 'map_back/storage/tile-service.json'),
    'CITY_TILE_DATA': os.environ['CITY_TILE_DATA'],
    'CITY_TILE_TIPPECANOE': str(prefix / 'bin/tippecanoe'),
    'CITY_TILE_HOST': '127.0.0.1',
    'CITY_TILE_PORT': '18744',
    'PYTHONPATH': f'{repo / "map_back"}:{repo}',
}
launcher = [base / 'bin/conda', 'run', '--no-capture-output', '--prefix', prefix, 'python']
services = (
    ('city-oem', repo / 'oem_service', ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '18745', '--workers', '1']),
    ('city-tile', repo, ['-m', 'tile_service.launcher']),
    ('city-backend', repo / 'map_back', ['-m', 'uvicorn', 'app.main:app',
                                      '--host', '127.0.0.1', '--port', '8000', '--workers', '1']),
)
for name, workdir, args in services:
    after = 'network.target' + (' city-tile.service city-oem.service' if name == 'city-backend' else '')
    text = f'''[Unit]
Description={name}
After={after}

[Service]
Type=simple
User={os.environ['CITY_USER']}
WorkingDirectory={str(workdir).replace('%', '%%')}
'''
    text += ''.join(f'Environment={quote(f"{key}={value}")}\n' for key, value in ({'PYTHONPATH': ''} if name == 'city-oem' else common).items())
    text += f'''ExecStart={command(([repo / 'oem_service/.venv/bin/python'] if name == 'city-oem' else launcher) + args)}
Restart=on-failure
RestartSec=5
TimeoutStopSec=120
KillMode=control-group
UMask=0077

[Install]
WantedBy=multi-user.target
'''
    target = out / f'{name}.service'
    target.write_text(text, encoding='utf-8')
    print(target)
PY
sudo install -m 644 "$CITY_DEPLOY_DIR/city-oem.service" /etc/systemd/system/city-oem.service
sudo install -m 644 "$CITY_DEPLOY_DIR/city-tile.service" /etc/systemd/system/city-tile.service
sudo install -m 644 "$CITY_DEPLOY_DIR/city-backend.service" /etc/systemd/system/city-backend.service
sudo systemd-analyze verify /etc/systemd/system/city-oem.service /etc/systemd/system/city-tile.service /etc/systemd/system/city-backend.service
sudo systemctl daemon-reload
sudo systemctl enable --now city-oem.service city-tile.service city-backend.service
sudo systemctl status city-oem.service city-tile.service city-backend.service --no-pager
```

预期三项均为 `active (running)`，以记录的用户运行。随后检查健康接口：

```bash
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
curl -fsS http://127.0.0.1:8000/api/health
sudo journalctl -u city-tile -u city-backend -n 80 --no-pager
```

初始化期间稍等再查；失败时查看日志，避免另起进程占用端口。应用服务均使用单 worker，不启用 `--reload`。

## 8. 配置域名、云安全组与 UFW

### 8.1 域名解析

在域名服务商的 DNS 控制台创建记录，例如 `map.example.com`：

| 项目 | 设置 |
| --- | --- |
| 记录类型 | A |
| 主机记录 | map |
| 记录值 | 服务器公网 IPv4 |
| AAAA | 仅在服务器 IPv6 确实可达时配置；已有错误记录应删除或修正 |

首次部署使用直接 DNS 解析，暂不套 CDN 代理，便于检查证书与大文件上传。服务器在路由器后时，需要将公网 TCP 80、443 转发到服务器。云服务器则在云控制台配置安全组。

**执行位置：服务器。** 输入实际域名，不加 `https://` 和路径。

```bash
read -r -p '网站域名，例如 map.example.com：' CITY_DOMAIN
export CITY_DOMAIN
printf 'export CITY_DOMAIN=%q\n' "$CITY_DOMAIN" >> "$CITY_DEPLOY_DIR/deploy.env"
dig +short A "$CITY_DOMAIN"
dig +short AAAA "$CITY_DOMAIN"
```

A 记录应返回服务器公网 IP；AAAA 存在时应指向可达的服务器 IPv6。可在自己的电脑上再次查询，确认外部解析结果。域名同时保存到部署位置文件，重新登录后用本路线第 7 节的四行命令恢复即可。

### 8.2 两层防火墙

云安全组与服务器 UFW 都需要放行，两者互不替代：

| 入站端口 | 来源 | 用途 |
| --- | --- | --- |
| 实际 SSH TCP 端口，常见为 22 | 自己当前公网 IP 或管理网段 | 登录维护 |
| TCP 80 | 所有访问者 | HTTP 跳转与证书验证 |
| TCP 443 | 所有访问者 | HTTPS 网站 |
| 8000、18744、18745 | 不开放 | 服务器内部通信 |

启用 IPv6 时，云安全组也配置相应 IPv6 规则。UDP 443 可用于 HTTP/3，本手册只开放 TCP，HTTPS 仍可使用 HTTP/1.1、HTTP/2。服务器需能出站访问 DNS、软件源及证书服务。

**执行位置：当前 SSH 会话。先确认实际 SSH 端口，再启用 UFW。**

```bash
printf '当前 SSH 连接：%s\n' "$SSH_CONNECTION"
sudo sshd -T | sed -n '/^port /p'
read -r -p '实际 SSH 端口，常见为 22：' CITY_SSH_PORT
sudo ufw allow "$CITY_SSH_PORT/tcp"
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw show added
sudo ufw enable
sudo ufw status verbose
```

保持这个 SSH 会话，再从本机打开第二个连接。确认能重新登录后再关闭原会话。自定义 SSH 端口要以实际连接端口为准；UFW 配置方法见 [Ubuntu 官方说明](https://ubuntu.com/server/docs/firewalls/)。

## 9. 安装 Caddy，启用 HTTPS

### 9.1 安装官方软件包

**执行位置：服务器，当前用户。** 安装包会建立 Caddy 自带的服务账户，只供 Caddy 使用；后端与切片仍以你的登录用户运行。

```bash
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
  -o "$CITY_DEPLOY_DIR/caddy-signing-key.asc"
sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
  "$CITY_DEPLOY_DIR/caddy-signing-key.asc"
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
  -o "$CITY_DEPLOY_DIR/caddy-stable.list"
sudo install -m 644 "$CITY_DEPLOY_DIR/caddy-stable.list" /etc/apt/sources.list.d/caddy-stable.list
sudo chmod a+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
sudo apt-get update
sudo apt-get install -y caddy
caddy version
```

软件源来自 [Caddy 官方安装说明](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)。

### 9.2 允许读取前端构建产物

**执行位置：服务器，项目环境已恢复。** Caddy 只需穿过项目父目录并读取 `map/dist/`。下面给父目录增加 Caddy 专属的通行权限，给构建产物增加读取权限，不更改所有者，不递归开放源码。

```bash
python - <<'PY'
import os
from pathlib import Path
import subprocess

dist = (Path(os.environ['CITY_REPO']) / 'map/dist').resolve()
assert (dist / 'index.html').is_file(), '请先构建前端'
for parent in reversed(dist.parents):
    subprocess.run(['sudo', 'setfacl', '-m', 'u:caddy:--x', str(parent)], check=True)
subprocess.run(['sudo', 'setfacl', '-R', '-m', 'u:caddy:r-X', str(dist)], check=True)
PY
sudo install -d /etc/systemd/system/caddy.service.d
printf '[Service]\nProtectHome=read-only\n' | \
  sudo tee /etc/systemd/system/caddy.service.d/city-static.conf >/dev/null
sudo systemctl daemon-reload
sudo -u caddy test -r "$CITY_REPO/map/dist/index.html"
```

最后一条命令成功退出表示文件权限通过。`ProtectHome=read-only` 允许 Caddy 在服务内读取已获授权的用户目录，支持源码放在 `/home/用户名/` 或 `/root/` 的情况。每次前端重新构建后重做本小节，构建过程可能替换整个 `dist/`。

### 9.3 生成完整网站配置

**执行位置：服务器，`city` 环境。** 若终端已重开，先执行本路线第 7 节的四行环境恢复命令，已保存的域名会一并恢复。

```bash
python - <<'PY'
import json
import os
from pathlib import Path

domain = os.environ['CITY_DOMAIN']
root = json.dumps(str(Path(os.environ['CITY_REPO']) / 'map/dist'), ensure_ascii=False)
text = '''DOMAIN {
    request_body {
        max_size 11GiB
    }

    @backend path /api /api/* /data-files /data-files/* /samples /samples/*
    handle @backend {
        reverse_proxy 127.0.0.1:8000 {
            transport http {
                dial_timeout 10s
                response_header_timeout 3600s
                read_timeout 3600s
                write_timeout 3600s
            }
        }
    }

    @private path /internal /internal/* /docs /docs/* /redoc /openapi.json
    handle @private {
        respond 404
    }

    @static path /cesium /cesium/* /assets /assets/*
    handle @static {
        root * ROOT
        file_server
    }

    handle {
        root * ROOT
        try_files {path} /index.html
        file_server
    }

    log
}
'''.replace('DOMAIN', domain).replace('ROOT', root)
target = Path(os.environ['CITY_DEPLOY_DIR']) / 'Caddyfile'
target.write_text(text, encoding='utf-8')
print(target)
PY
caddy fmt --overwrite "$CITY_DEPLOY_DIR/Caddyfile"
caddy adapt --config "$CITY_DEPLOY_DIR/Caddyfile" --adapter caddyfile >/dev/null
```

`11GiB` 请求体上限容纳 10 GiB ZIP 及 multipart 边界；GeoJSON 应用上限为 1 GiB。使用流式代理，保留 `Range`、`Content-Range`、`Accept-Ranges`、`ETag`，不缓冲请求体或整体 gzip 压缩 PMTiles。

代理超时为 3600 秒，前置 CDN、网关也须允许相同体积和耗时。`handle` 保留 `/api/` 等前缀；`/cesium/`、`/assets/` 缺失文件返回 404。

**首次替换 Caddy 默认配置前保留副本。** 已经运行其他网站的服务器，应将生成的站点块合并进现有配置，保留其他站点。

```bash
sudo cp -a /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.before-city-$(date +%Y%m%d-%H%M%S)"
sudo install -m 644 "$CITY_DEPLOY_DIR/Caddyfile" /etc/caddy/Caddyfile
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl enable caddy
sudo systemctl restart caddy
sudo systemctl status caddy --no-pager
sudo journalctl -u caddy -n 80 --no-pager
```

预期验证输出 `Valid configuration`，服务为 `active (running)`。Caddy 随后申请可信证书、自动续期，并将 HTTP 跳转到 HTTPS。域名须已解析，公网 TCP 80、443 须到达 Caddy。参见 [自动 HTTPS](https://caddyserver.com/docs/automatic-https) 和 [Let’s Encrypt 免费证书说明](https://letsencrypt.org/docs/faq/)。

## 10. 完成服务器验收

### 10.1 服务与公网入口

**执行位置：服务器；域名检查也在自己电脑上执行一次。**

```bash
sudo systemctl is-enabled city-oem city-tile city-backend caddy
sudo systemctl is-active city-oem city-tile city-backend caddy
sudo ss -lntp
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
curl -I "http://$CITY_DOMAIN"
curl -fsS "https://$CITY_DOMAIN/api/health"
curl -I "https://$CITY_DOMAIN/cesium/Assets/approximateTerrainHeights.json"
curl -I "https://$CITY_DOMAIN/internal/render-source/test/1.0.0"
```

预期四项服务均已启用且活动；8000、18744、18745 仅绑定 `127.0.0.1`；HTTP 返回 HTTPS 跳转；HTTPS 健康接口返回 `ok`，OEM 健康接口返回 `ready: true`；Cesium 静态资源返回 200；内部接口返回 404。不要使用 `curl -k` 跳过证书验证。

### 10.2 页面、上传与 Range 请求

在浏览器打开 `https://你的域名`：

1. 确认页面可打开，浏览器没有证书错误，开发者工具中无静态文件 404、接口 502 或脚本错误。
2. 上传一个自己的小型 GeoJSON，确认登记、查询和地图加载成功，切片完成后出现正式显示产物。
3. 在浏览器网络面板找到 `/api/render-files/{key}/map.pmtiles`，复制 URL，在终端验证：

```bash
read -r -p '已发布 PMTiles 的完整 HTTPS URL：' CITY_PMTILES_URL
curl -sS -D - -o /dev/null -H 'Range: bytes=0-16383' "$CITY_PMTILES_URL"
```

预期状态为 `206 Partial Content`，包含 `Content-Range`、`Accept-Ranges` 和 `ETag`，没有整体 gzip 编码。若切片失败，先查切片日志；视野接口仍能显示数据不代表切片成功。

### 10.3 开机启动与恢复

安排一次服务器重启，重新登录后运行 10.1 的服务与健康检查，确认不用手动激活 Conda 或开启终端即可访问。重启命令为 `sudo reboot`，它会断开当前 SSH。

按第 12 节完成一次停服备份，并在可停机的时段恢复该备份，确认原有资产、场景、识别任务和切片产物可读。恢复前仍保留当前数据目录。

视觉检查由使用者完成：复核地图显示、移动端布局、长文本折行和大数据量下的交互表现。

## 11. 后续更新与日常启停

<details>
<summary>展开已有部署的更新、首次接入 OEM 与启停命令</summary>

已有 OEM 时跳过 11.4、11.7；首次接入 OEM 按顺序执行。这里的 `deploy.env` 已由首次部署第 3.3 节生成。

### 11.1. 恢复环境

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate city
cd "$CITY_REPO"
```

### 11.2. 停服备份

```bash
sudo systemctl stop city-backend city-tile
if systemctl cat city-oem.service >/dev/null 2>&1; then sudo systemctl stop city-oem; fi
```

```bash
CITY_BACKUP="$HOME/city-backups/$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 -p "$CITY_BACKUP"
cp -a "$CITY_REPO/map_back/storage" "$CITY_BACKUP/storage"
cp -a "$CITY_TILE_DATA" "$CITY_BACKUP/tile-data"
mkdir "$CITY_BACKUP/deploy-config"
for filename in deploy.env Caddyfile city-backend.service city-tile.service city-oem.service; do
  test ! -f "$CITY_DEPLOY_DIR/$filename" || cp -a "$CITY_DEPLOY_DIR/$filename" "$CITY_BACKUP/deploy-config/"
done
test ! -f "$CITY_REPO/map_back/.env" || cp -a "$CITY_REPO/map_back/.env" "$CITY_BACKUP/backend.env"
cp -a "$CITY_REPO/map/.env.local" "$CITY_BACKUP/frontend.env.local"
test ! -f "$CITY_REPO/oem_service/.env" || cp -a "$CITY_REPO/oem_service/.env" "$CITY_BACKUP/oem.env"
test ! -d "$CITY_REPO/oem_service/storage" || cp -a "$CITY_REPO/oem_service/storage" "$CITY_BACKUP/oem-storage"
git rev-parse HEAD > "$CITY_BACKUP/source-commit.txt"
```

### 11.3. 拉取代码

```bash
git -C "$CITY_REPO" pull --ff-only
```

### 11.4. 设置变量（首次接入 OEM）

保留已有 `.env`。首次缺少文件时复制，再编辑 OEM 地址、设备和两端相同的令牌：

```bash
for component in map_back oem_service; do
  test -f "$CITY_REPO/$component/.env" || cp "$CITY_REPO/$component/.env.example" "$CITY_REPO/$component/.env"
done
nano "$CITY_REPO/map_back/.env" "$CITY_REPO/oem_service/.env"
```

主后端 `.env`：

```dotenv
OEM_SERVICE_URL=http://127.0.0.1:18745
OEM_SERVICE_TOKEN=自己生成的同一个令牌
```

OEM `.env`：

```dotenv
OEM_MODEL_DIR=models
OEM_STORAGE=storage
OEM_DEVICE=cuda:0
OEM_SERVICE_TOKEN=自己生成的同一个令牌
```

### 11.5. 安装依赖、构建

主平台继续使用原 Conda 环境，OEM 使用独立 Python 3.11 环境。GPU：

```bash
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
pnpm build
cd "$CITY_REPO/oem_service"
nvidia-smi
uv sync --python 3.11 --locked --no-dev --no-install-package torch --inexact
uv pip install "torch==2.7.1+cu128" --index-url https://download.pytorch.org/whl/cu128
uv run --no-sync python scripts/download_models.py --model all
```

<details>
<summary>CPU：替换 OEM 的两条 GPU 依赖命令</summary>

```bash
cd "$CITY_REPO/oem_service"
uv sync --python 3.11 --locked --no-dev
uv run --no-sync python scripts/download_models.py --model all
```

OEM `.env` 设置 `OEM_DEVICE=cpu`。

</details>

### 11.6. 更新数据库

```bash
cd "$CITY_REPO/map_back"
MAP_STORAGE_DIR="$CITY_REPO/map_back/storage" python -m alembic upgrade head
```

沿用原数据库配置；自定义 `MAP_DATABASE_URL` 时保持与后台服务一致。保留完整 `storage`，不删除数据库或文件。

### 11.7. 首次加入 OEM 服务（已有时跳过）

<details>
<summary>展开一次性的 OEM 服务配置命令</summary>
只新增 OEM 的 unit，保留原后端、切片和 Caddy 配置：

```bash
if ! systemctl cat city-oem.service >/dev/null 2>&1; then
python - <<'PY'
import os
from pathlib import Path
repo = Path(os.environ['CITY_REPO'])
deploy = Path(os.environ['CITY_DEPLOY_DIR'])
def quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'
unit = f"""[Unit]
Description=city-oem
After=network.target

[Service]
Type=simple
User={os.environ['CITY_USER']}
WorkingDirectory={str(repo / 'oem_service').replace('%', '%%')}
Environment=PYTHONPATH=
ExecStart={quote(repo / 'oem_service/.venv/bin/python')} -m uvicorn app.main:app --host 127.0.0.1 --port 18745 --workers 1
Restart=on-failure
RestartSec=5
TimeoutStopSec=120
KillMode=control-group
UMask=0077

[Install]
WantedBy=multi-user.target
"""
(deploy / 'city-oem.service').write_text(unit, encoding='utf-8')
PY
sudo install -m 644 "$CITY_DEPLOY_DIR/city-oem.service" /etc/systemd/system/city-oem.service
sudo systemd-analyze verify /etc/systemd/system/city-oem.service
sudo systemctl daemon-reload
sudo systemctl enable city-oem.service
fi
```

</details>

### 11.8. 启动、状态、停止、重启

```bash
# 启动
sudo systemctl start city-oem city-tile city-backend
# 状态
sudo systemctl status city-oem city-tile city-backend caddy --no-pager
# 停止
sudo systemctl stop city-backend city-oem city-tile
# 重启
sudo systemctl restart city-oem city-tile city-backend
```

按需执行对应一行。

### 11.9. 检查服务

```bash
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
```

主后端与切片为 `status=ok`；OEM 为 `ready=true`、`job_purge=true`，`models` 中两种模型均为 `available=true`，GPU 的 `device=cuda:0`。刷新网页检查地图和一次识别发布。

</details>

<details>
<summary>恢复备份、实例恢复与排障</summary>

### 12.2 恢复到当前目录

**执行位置：服务器，恢复项目环境后。** 输入一次完整备份目录。下面将当前存储改名留存，再复制备份，路径不会改变。

```bash
read -r -p '完整备份目录：' CITY_RESTORE
test -s "$CITY_RESTORE/storage/catalog.db"
test -d "$CITY_RESTORE/tile-data"
```

两个检查均成功后继续：

```bash
sudo systemctl stop city-backend city-tile
if systemctl cat city-oem.service >/dev/null 2>&1; then sudo systemctl stop city-oem; fi
CITY_RESTORE_STAMP="$(date +%Y%m%d-%H%M%S)"
mv "$CITY_REPO/map_back/storage" "$CITY_REPO/map_back/storage.before-$CITY_RESTORE_STAMP"
mv "$CITY_TILE_DATA" "$CITY_TILE_DATA.before-$CITY_RESTORE_STAMP"
cp -a "$CITY_RESTORE/storage" "$CITY_REPO/map_back/storage"
if [ -d "$CITY_RESTORE/oem-storage" ]; then
  if [ -d "$CITY_REPO/oem_service/storage" ]; then
    mv "$CITY_REPO/oem_service/storage" "$CITY_REPO/oem_service/storage.before-$CITY_RESTORE_STAMP"
  fi
  cp -a "$CITY_RESTORE/oem-storage" "$CITY_REPO/oem_service/storage"
fi
test ! -f "$CITY_RESTORE/backend.env" || cp -a "$CITY_RESTORE/backend.env" "$CITY_REPO/map_back/.env"
test ! -f "$CITY_RESTORE/oem.env" || cp -a "$CITY_RESTORE/oem.env" "$CITY_REPO/oem_service/.env"

cp -a "$CITY_RESTORE/tile-data" "$CITY_TILE_DATA"
```

恢复与备份匹配的源码版本后，复制前端配置、安装依赖并重新构建：

```bash
cp -a "$CITY_RESTORE/frontend.env.local" "$CITY_REPO/map/.env.local"
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes \
  --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" \
  -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
pnpm build
```

按本路线第 9.2 节补齐 Caddy 读取权限。用较新代码读取旧备份时先执行迁移；回退代码时恢复与旧代码匹配的完整数据备份，不以数据库降级代替恢复。

```bash
unset MAP_DATABASE_URL
cd "$CITY_REPO/map_back"
MAP_STORAGE_DIR="$CITY_REPO/map_back/storage" python -m alembic upgrade head
sudo systemctl start city-oem city-tile city-backend
curl -fsS http://127.0.0.1:8000/api/health
```

随后检查旧资产、场景、识别任务和切片显示。确认恢复成功后，再安排清理 `.before-时间戳` 目录。

### 12.3 从 Windows 或另一台服务器迁移

在原机器停止服务，复制完整 `storage/` 和匹配版本源码。Linux 切片队列可从空目录启动，后端会按正式数据重新排队。将完整 `storage/` 放到新源码的 `map_back/storage/`，保留 `tile-service.json` 中的令牌，将 `url`、`backend` 分别设为 `http://127.0.0.1:18744`、`http://127.0.0.1:8000`，再执行本节的数据库迁移。

新服务器重新记录自己的用户、源码目录和 Conda 路径，重新生成 systemd 与 Caddy 配置，不直接安装旧机器的绝对路径配置。保持原来的切片令牌，修正其中的地址；域名变更时同步修改 DNS 和底图平台的访问域名。

## 13. 按现象排障

| 现象 | 检查与处理 |
| --- | --- |
| 激活环境后命令找不到 | `conda info --envs` 查看环境；`command -v python node pnpm uv` 确认来自项目环境；按本路线第 7 节恢复终端 |
| 服务报 `CHDIR`、`EXEC` 或找不到 Conda | `sudo systemctl cat city-backend`，核对实际路径、用户和目录是否仍存在；重新生成第 7 节配置 |
| 服务启动频繁失败 | `sudo journalctl -u city-backend -u city-tile -n 100 --no-pager`；修复日志中的原因后执行 `sudo systemctl reset-failed city-backend city-tile`，再启动 |
| 端口被占用 | `sudo ss -lntp` 找到旧进程所属服务；关闭手动前台实例或旧服务，再启动 systemd 服务 |
| 后端提示缺表 | 确认在实际 `map_back/` 执行迁移，`MAP_STORAGE_DIR` 与服务一致，未被旧 `MAP_DATABASE_URL` 覆盖 |
| 证书申请失败 | `dig +short A "$CITY_DOMAIN"`、`dig +short AAAA "$CITY_DOMAIN"`；检查云安全组、UFW、路由转发、80/443 占用及 `sudo journalctl -u caddy -n 100 --no-pager`；CAA 限制也会影响签发 |
| HTTPS 502 | 先请求服务器本机 `/api/health`，再看后端日志；确认 Caddy 代理到 `127.0.0.1:8000` |
| 网页 403 或日志 `permission denied` | 重做第 9.2 节，检查 `sudo -u caddy test -r "$CITY_REPO/map/dist/index.html"` 和 `sudo systemctl cat caddy` 中的 `ProtectHome`；不使用递归 `chmod 777` |
| `/cesium/` 返回 404 | 检查完整构建产物，重新 `pnpm build`；Workers、ThirdParty、Assets、Widgets 都应存在 |
| 上传返回 413 | 核对 Caddy 11GiB 请求体上限、项目自身文件限额，以及前置 CDN/网关限额 |
| 上传中断、超时或磁盘不足 | 查看 Caddy 与后端日志、`df -h`；计入数据库索引、原文件、ZIP、解包及切片暂存，不只看上传文件大小 |
| 切片不启动或版本不符 | 请求 `http://127.0.0.1:18744/health`；检查共享配置、工具版本、两个工具的绝对路径及切片日志 |
| 切片 401 或来源校验失败 | 检查两端读取同一 `map_back/storage/tile-service.json`，`url` 为 `http://127.0.0.1:18744`，`backend` 为 `http://127.0.0.1:8000`；修改后重启两端 |
| 地图能显示但没有 PMTiles | 检查切片任务和日志，确认正式产物发布；视野接口可在切片不可用时继续显示 |
| 在线底图、地形或行政边界失败 | 浏览器网络面板检查 Key/Token、域名授权及外部网络；网页和健康接口成功与在线底图连通是两项检查 |

上传限额由 `map_back/.env` 控制，修改后重启后端。

</details>
