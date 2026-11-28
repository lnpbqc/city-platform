# Linux 非 systemd 部署手册

适用于 Ubuntu 22.04／24.04 的容器或其他非 systemd 环境，使用 Supervisor 管理服务。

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
OEM_SERVICE_TOKEN=EeoZSPCByYM3V2SVtcAkpyAPLdCC_BD5ndq7r6Mgfmc
```

`oem_service/.env`：

```dotenv
OEM_MODEL_DIR=models
OEM_STORAGE=storage
OEM_DEVICE=cuda:0
OEM_SERVICE_TOKEN=EeoZSPCByYM3V2SVtcAkpyAPLdCC_BD5ndq7r6Mgfmc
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

## 7. 恢复环境，安装 Supervisor

**执行位置：服务器，当前登录用户。**

```bash
source "$HOME/.config/city/deploy.env"
source "$CITY_CONDA_BASE/etc/profile.d/conda.sh"
conda activate city
cd "$CITY_REPO"
python -m pip install supervisor==4.3.0
supervisord --version
```

预期版本为 `4.3.0`。Supervisor 安装到现有 Conda 环境；安装方式见 [官方说明](https://supervisord.org/installing.html)。

确认 8000、18744、18745 端口空闲：

```bash
ss -lntp
```

## 8. 生成后台服务配置

**执行位置：服务器，`city` 环境。** 按已保存路径生成 Supervisor 配置；日志和管理 socket 位于 `~/.config/city/`。

```bash
python - <<'PY'
import json
import os
from pathlib import Path
import shlex

repo = Path(os.environ['CITY_REPO'])
prefix = Path(os.environ['CITY_ENV_PREFIX'])
deploy = Path(os.environ['CITY_DEPLOY_DIR'])
logs = deploy / 'logs'
logs.mkdir(parents=True, exist_ok=True)
socket = deploy / 'supervisor.sock'

def literal(value):
    return str(value).replace('%', '%%')

environment = {
    'HOME': os.environ['CITY_USER_HOME'],
    'PATH': f'{prefix / "bin"}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
    'PYTHONUNBUFFERED': '1',
    'MAP_STORAGE_DIR': str(repo / 'map_back/storage'),
    'CITY_TILE_CONFIG': str(repo / 'map_back/storage/tile-service.json'),
    'CITY_TILE_DATA': os.environ['CITY_TILE_DATA'],
    'CITY_TILE_TIPPECANOE': str(prefix / 'bin/tippecanoe'),
    'CITY_TILE_HOST': '127.0.0.1',
    'CITY_TILE_PORT': '18744',
    'PYTHONPATH': f'{repo / "map_back"}:{repo}',
}
text = f'''[unix_http_server]
file={literal(socket)}
chmod=0600

[supervisord]
logfile={literal(logs / 'supervisord.log')}
logfile_maxbytes=10MB
logfile_backups=3
pidfile={literal(deploy / 'supervisord.pid')}
childlogdir={literal(logs)}
umask=0077
environment=''' + ','.join(f'{key}={literal(json.dumps(value, ensure_ascii=False))}'
                           for key, value in environment.items()) + f'''

[rpcinterface:supervisor]
supervisor.rpcinterface_factory=supervisor.rpcinterface:make_main_rpcinterface

[supervisorctl]
serverurl=unix://{literal(socket)}
'''
programs = (
    ('city-oem', repo / 'oem_service', [repo / 'oem_service/.venv/bin/python', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '18745', '--workers', '1'], 15, 'true'),
    ('city-tile', repo, [prefix / 'bin/python', '-m', 'tile_service.launcher'], 10, 'true'),
    ('city-backend', repo / 'map_back', [prefix / 'bin/python', '-m', 'uvicorn',
        'app.main:app', '--host', '127.0.0.1', '--port', '8000', '--workers', '1'], 20, 'true'),
    ('city-web', repo, ['/usr/bin/caddy', 'run', '--config', '/etc/caddy/Caddyfile',
        '--adapter', 'caddyfile'], 30, 'false'),
)
for name, directory, args, priority, autostart in programs:
    text += f'''
[program:{name}]
command={literal(shlex.join([str(arg) for arg in args]))}
directory={literal(directory)}
priority={priority}
autostart={autostart}
autorestart=true
startsecs=3
startretries=3
stopasgroup=true
killasgroup=true
stopwaitsecs=120
redirect_stderr=true
stdout_logfile={literal(logs / f'{name}.log')}
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=3
'''
    if name == 'city-oem':
        text += 'environment=PYTHONPATH=""\n'

target = deploy / 'supervisord.conf'
target.write_text(text, encoding='utf-8')
target.chmod(0o600)
print(f'配置已生成：{target}')
PY
```

后端、切片和 OEM 自动启动，网站入口在第 10 节配置完成后启动。配置字段见 [Supervisor 官方说明](https://supervisord.org/configuration.html)。

## 9. 启动后端、切片和 OEM

**执行位置：同一服务器终端。** 清除终端中的配置覆盖，按生成的配置启动 Supervisor：

```bash
unset MAP_DATABASE_URL CITY_TILE_SERVICE_URL CITY_TILE_TOKEN CITY_TILE_BACKEND_ORIGIN
supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"
```

Supervisor 转入后台运行。约五秒后查询状态：

```bash
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
curl -fsS http://127.0.0.1:8000/api/health
```

预期 `city-tile`、`city-backend`、`city-oem` 为 `RUNNING`，`city-web` 为 `STOPPED`。后端和切片返回 `status: ok`，切片还有 `worker_alive: true`；OEM 返回 `ready: true`。

若显示 `STARTING`，稍等后再查；`BACKOFF`、`FATAL` 则查对应日志：

```bash
tail -n 80 "$CITY_DEPLOY_DIR/logs/city-tile.log"
tail -n 80 "$CITY_DEPLOY_DIR/logs/city-backend.log"
```

## 10. 配置 IP 访问、端口映射和 HTTP

### 10.1 确认访问地址

从平台的端口映射记录中获取节点 IP 和节点端口。

| 访问位置 | 地址 |
| --- | --- |
| 你的电脑 | `http://节点IP:节点端口/` |
| 容器内部 | `http://127.0.0.1/` |

可选域名：将域名的 A 记录指向同一入口 IP，使用 `http://域名:节点端口/` 访问，Caddy 配置保持不变。

### 10.2 检查容器网络与防火墙

以下以节点端口 65001 映射容器端口 80 为例，在平台或宿主机配置：

| 配置项 | 值 |
| --- | --- |
| 协议 | TCP |
| 节点端口 | 65001 |
| 容器端口 | 80 |

节点和网络防火墙放行 TCP 65001，保留现有 SSH 入口。后端 8000、切片 18744 仅监听容器内的 `127.0.0.1`。

平台或宿主机管理员负责端口映射与外层防火墙，容器内不启用 UFW。使用内网节点 IP 时，访问电脑需要能到达该网络；互联网访问需配置公网入口。

### 10.3 安装 Caddy

**执行位置：服务器，当前用户。**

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

Caddy 由 Supervisor 以当前用户运行，读取 `map/dist/`。监听 80 需要 root 或管理员授予的低端口绑定权限。

### 10.4 生成完整 HTTP 网站配置

**执行位置：服务器，`city` 环境。** 以下命令覆盖生成 `$CITY_DEPLOY_DIR/Caddyfile`：

```bash
python - <<'PY'
import json
import os
from pathlib import Path

root = json.dumps(str(Path(os.environ['CITY_REPO']) / 'map/dist'), ensure_ascii=False)
text = ''':80 {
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
'''.replace('ROOT', root)
target = Path(os.environ['CITY_DEPLOY_DIR']) / 'Caddyfile'
target.write_text(text, encoding='utf-8')
print(target)
PY
caddy fmt --overwrite "$CITY_DEPLOY_DIR/Caddyfile"
caddy adapt --config "$CITY_DEPLOY_DIR/Caddyfile" --adapter caddyfile >/dev/null
```

`:80` 表示监听容器内的 HTTP 80。参数说明见 [Caddy 官方文档](https://caddyserver.com/docs/caddyfile/concepts#addresses)。

`11GiB` 请求体上限容纳 10 GiB ZIP 及 multipart 边界；GeoJSON 应用上限为 1 GiB。使用流式代理，保留 `Range`、`Content-Range`、`Accept-Ranges`、`ETag`，不缓冲请求体或整体 gzip 压缩 PMTiles。

代理超时设为 3600 秒，用于等待大文件上传、处理及响应；前置 CDN、网关也须允许相同体积和耗时。代理路径使用 `handle`，保留原始 `/api/` 等前缀。`/cesium/` 和 `/assets/` 下缺失的静态文件直接返回 404，便于定位构建缺失。

### 10.5 安装配置并启动网站

覆盖写入 Caddy 配置并验证：

```bash
sudo install -m 644 "$CITY_DEPLOY_DIR/Caddyfile" /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

看到 `Valid configuration` 后，编辑 Supervisor 配置：

```bash
nano "$CITY_DEPLOY_DIR/supervisord.conf"
```

在 `[program:city-web]` 段内将 `autostart=false` 改为 `autostart=true`，保存退出，然后加载变更：

```bash
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" reread
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" update
caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status
tail -n 80 "$CITY_DEPLOY_DIR/logs/city-web.log"
ss -lntp
```

预期四项服务为 `RUNNING`，Caddy 监听容器内的 80。在容器内部直接用 IP 检查：

```bash
curl -I http://127.0.0.1/
curl -fsS http://127.0.0.1/api/health
```

网页应返回 200，健康接口应返回 `status: ok`。

在自己的 Windows PowerShell 中输入平台访问地址，例如 `http://节点IP:65001`：

```powershell
$cityAccessUrl = (Read-Host '平台访问地址，不带结尾斜杠').TrimEnd('/')
curl.exe -I "$cityAccessUrl/"
curl.exe -fsS "$cityAccessUrl/api/health"
```

预期首页返回 200，健康接口返回 `status: ok`。浏览器打开同一地址。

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
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" stop city-backend city-tile
if supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status city-oem >/dev/null 2>&1; then
  supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" stop city-oem
fi
```

```bash
CITY_BACKUP="$HOME/city-backups/$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 -p "$CITY_BACKUP"
cp -a "$CITY_REPO/map_back/storage" "$CITY_BACKUP/storage"
cp -a "$CITY_TILE_DATA" "$CITY_BACKUP/tile-data"
mkdir "$CITY_BACKUP/deploy-config"
for filename in deploy.env supervisord.conf Caddyfile; do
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
只向原 Supervisor 配置加入 OEM，原服务和 Caddy 配置保留。

```bash
python - <<'PY'
import os, re, shlex
from pathlib import Path
repo = Path(os.environ['CITY_REPO'])
deploy = Path(os.environ['CITY_DEPLOY_DIR'])
target = deploy / 'supervisord.conf'
text = target.read_text(encoding='utf-8')
if not re.search(r'^\[program:city-oem\]\s*$', text, re.M):
    quote = lambda value: shlex.quote(str(value)).replace('%', '%%')
    (deploy / 'logs').mkdir(exist_ok=True)
    text += f"""

[program:city-oem]
command={quote(repo / 'oem_service/.venv/bin/python')} -m uvicorn app.main:app --host 127.0.0.1 --port 18745 --workers 1
directory={str(repo / 'oem_service').replace('%', '%%')}
environment=PYTHONPATH=""
priority=15
autostart=true
autorestart=true
startsecs=3
startretries=3
stopasgroup=true
killasgroup=true
stopwaitsecs=120
redirect_stderr=true
stdout_logfile={str(deploy / 'logs/city-oem.log').replace('%', '%%')}
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=3
"""
    target.write_text(text, encoding='utf-8')
PY
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" reread
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" update city-oem
```

</details>

### 11.8. 启动、状态、停止、重启

```bash
# 启动
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" start city-oem city-tile city-backend
# 状态
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status
# 停止
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" stop city-backend city-oem city-tile
# 重启
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" restart city-oem city-tile city-backend
```

按需执行对应一行；首次加入时 OEM 已自动启动，显示 `ALREADY_STARTED` 表示已在运行。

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

先选择一次完整备份：

```bash
read -r -p '完整备份目录：' CITY_RESTORE
test -s "$CITY_RESTORE/storage/catalog.db"
test -d "$CITY_RESTORE/tile-data"
```

两个检查均成功后继续。当前数据改名留存，再复制备份：

```bash
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" stop city-backend city-tile
if supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status city-oem >/dev/null 2>&1; then
  supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" stop city-oem
fi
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
cp -a "$CITY_RESTORE/frontend.env.local" "$CITY_REPO/map/.env.local"
```

恢复与备份匹配的源码版本后，安装依赖、执行迁移并构建前端：

```bash
cd "$CITY_REPO/map_back"
uv export --locked --no-dev --no-emit-project --no-hashes \
  --output-file "$CITY_DEPLOY_DIR/backend-requirements.txt"
python -m pip install -r "$CITY_DEPLOY_DIR/backend-requirements.txt" \
  -r "$CITY_REPO/tile_service/requirements.txt"
python -m pip check
unset MAP_DATABASE_URL
MAP_STORAGE_DIR="$CITY_REPO/map_back/storage" python -m alembic upgrade head
cd "$CITY_REPO/map"
pnpm install --frozen-lockfile
pnpm build
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" start city-oem city-tile city-backend
curl -fsS http://127.0.0.1:8000/api/health
```

用新代码读取旧备份时先迁移；回退代码时恢复与旧代码匹配的完整数据备份。检查资产、场景、识别任务和切片显示，确认恢复成功后再清理 `.before-时间戳` 目录。

### 12.3 迁移到另一实例

在原实例停服，复制完整 `storage/` 与匹配源码。新实例的切片工作目录可以从空目录启动，后端根据正式数据重新排队。保留切片令牌，`tile-service.json` 中的 `url`、`backend` 分别使用 `http://127.0.0.1:18744`、`http://127.0.0.1:8000`。

按新实例实际的用户、源码和 Conda 路径重新生成 Supervisor 与 Caddy 配置，不直接使用旧绝对路径配置。访问地址变化时，同步核对在线底图平台允许的访问来源。

## 13. 验收

### 13.1 服务和 HTTP

在服务器执行：

```bash
supervisorctl -c "$CITY_DEPLOY_DIR/supervisord.conf" status
ss -lntp
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:18744/health
curl -fsS http://127.0.0.1:18745/health
curl -I http://127.0.0.1/
curl -fsS http://127.0.0.1/api/health
curl -I http://127.0.0.1/cesium/Assets/approximateTerrainHeights.json
curl -I http://127.0.0.1/internal/render-source/test/1.0.0
```

四项服务应为 `RUNNING`；Caddy 监听容器内的 80，8000、18744、18745 只监听 `127.0.0.1`；网页和 Cesium 静态文件返回 200，主后端健康接口返回 `ok`，OEM 返回 `ready: true`，内部接口返回 404。退出并重新登录 SSH 后，再次确认状态与健康接口。

在自己的电脑上使用平台访问地址重复第 10.5 节的两个请求，验证节点端口映射。

### 13.2 页面、上传与 PMTiles

浏览器打开平台访问地址，确认页面加载，开发者工具无脚本错误、静态资源 404 或接口 502。上传自己的小型 GeoJSON，检查登记、查询、地图显示和切片发布。

在网络面板找到 `/api/render-files/{key}/map.pmtiles`，复制完整 URL，在终端执行：

```bash
read -r -p '已发布 PMTiles 的完整 HTTP URL：' CITY_PMTILES_URL
curl -sS -D - -o /dev/null -H 'Range: bytes=0-16383' "$CITY_PMTILES_URL"
```

预期 `206 Partial Content`，包含 `Content-Range`、`Accept-Ranges`、`ETag`，没有归档整体 gzip 编码。视野接口能显示数据与切片发布成功分别检查。

### 13.3 数据恢复与实例恢复

按第 12 节完成一次停服备份和恢复，检查资产、场景、识别任务与显示产物。实例重启后，按 11.3 恢复并检查服务；配置了平台启动命令的，确认其自动启动结果。

视觉检查由使用者完成，复核地图显示、移动端布局、长文本折行和大数据量下的交互表现。

## 14. 按现象排障

| 现象 | 检查与处理 |
| --- | --- |
| 找不到 Supervisor 命令 | 恢复本路线第 7 节的环境，检查 `command -v supervisord supervisorctl python` |
| 管理连接不存在 | 先启动 `supervisord -c "$CITY_DEPLOY_DIR/supervisord.conf"`，再查询；查看 `logs/supervisord.log` |
| 提示已有 Supervisor | 使用同一配置的 `supervisorctl` 管理进程 |
| 应用 BACKOFF 或 FATAL | 查看 `logs/city-tile.log`、`logs/city-backend.log`；修复原因后用 `supervisorctl` 启动对应程序 |
| 后端缺表或读到空库 | 检查 `MAP_STORAGE_DIR`，清除旧 `MAP_DATABASE_URL`，在 `map_back/` 对同一数据库执行迁移 |
| 端口占用 | `ss -lntp` 确定旧进程，停止其原启动入口，再由 Supervisor 启动 |
| Caddy 不能监听容器内的 80 | 检查端口占用和低端口绑定权限；当前普通用户需管理员授权 |
| 容器内正常，电脑访问超时 | 检查电脑到节点的网络、平台 65001→80 映射及网络防火墙 |
| HTTP 意外跳转到 HTTPS | 检查生效的 Caddyfile 站点行是 `:80 {`，验证并重新加载；再检查浏览器或前置代理的 HTTPS 强制设置 |
| HTTP 502 | 先请求本机 8000 健康接口，再看后端日志和网站代理配置 |
| 静态资源 404 | 检查 `map/dist/` 完整性和 Caddy 静态根目录，重新构建前端 |
| 上传 413 或中断 | 核对代理 11GiB 上限、应用文件限额、前置网关限制、超时和 `df -h` |
| 切片失败或没有产物 | 检查切片健康接口、固定工具版本、同一份连接配置及切片日志 |
| 在线底图失败 | 浏览器网络面板检查 Key/Token、域名授权和外部网络 |

</details>
