"""Generate deployment files without replacing existing configuration by default."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
from urllib.parse import unquote

from dotenv import dotenv_values


def write(path, text, replace=False, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    if replace or not path.exists():
        path.write_text(text, encoding='utf-8', newline='\n')
        path.chmod(mode)
    print(path)


def systemd_quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


def data_path(repo, component, name, default):
    env = dotenv_values(repo / component / '.env', encoding='utf-8-sig')
    path = Path(os.environ.get(name) or env.get(name) or default)
    return path if path.is_absolute() else repo / component / path


def backup(repo, out):
    storage = data_path(repo, 'map_back', 'MAP_STORAGE_DIR', repo / 'map_back/storage')
    backend_env = dotenv_values(repo / 'map_back/.env', encoding='utf-8-sig')
    url = os.environ.get('MAP_DATABASE_URL') or backend_env.get('MAP_DATABASE_URL')
    if url and (not url.startswith('sqlite:///') or ':memory:' in url or '?' in url):
        raise ValueError('Back up the custom database separately before updating; this command supports SQLite file URLs only')
    database = Path(unquote(url[len('sqlite:///'):])) if url else storage / 'catalog.db'
    if not database.is_absolute():
        database = repo / 'map_back' / database
    if not database.is_file():
        raise FileNotFoundError(f'Database not found: {database}; check configuration before updating')
    target = Path.home() / 'city-backups' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    target.mkdir(parents=True, mode=0o700)
    sources = {'storage': storage, 'oem-storage': data_path(repo, 'oem_service', 'OEM_STORAGE', repo / 'oem_service/storage')}
    sources['building-storage'] = data_path(repo, 'building_service', 'BUILDING_STORAGE', repo / 'building_service/storage')
    if os.name != 'nt':
        sources['tile-data'] = Path(os.environ.get('CITY_TILE_DATA', Path.home() / '.local/share/city-tile'))
    manifest = {}
    for name, source in sources.items():
        if source.exists():
            shutil.copytree(source, target / name)
            manifest[name] = str(source.resolve())
    # Also capture a database explicitly configured outside the storage tree, including WAL/SHM.
    for suffix in ('', '-wal', '-shm'):
        source = Path(str(database) + suffix)
        if source.exists():
            shutil.copy2(source, target / ('database.db' + suffix))
    manifest['database.db'] = str(database.resolve())
    for name, source in {'backend.env': repo / 'map_back/.env', 'frontend.env.local': repo / 'map/.env.local', 'oem.env': repo / 'oem_service/.env',
                         'building.env': repo / 'building_service/.env'}.items():
        if source.exists():
            shutil.copy2(source, target / name)
    if out.exists():
        shutil.copytree(out, target / 'deploy-config', ignore=shutil.ignore_patterns('*.sock', '*.pid', 'logs'))
    revision = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout
    write(target / 'source-commit.txt', revision)
    write(target / 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    print(f'Backup: {target}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manager', choices=('systemd', 'supervisor', 'backup', 'permissions'))
    parser.add_argument('--replace', action='store_true', help='regenerate deployment files; business .env and tile token remain unchanged')
    args = parser.parse_args()
    repo = Path(os.environ.get('CITY_REPO', Path(__file__).resolve().parents[1])).resolve()
    home = Path(os.environ.get('CITY_USER_HOME', Path.home()))
    out = Path(os.environ.get('CITY_DEPLOY_DIR', home / '.config/city'))
    if args.manager == 'backup':
        backup(repo, out)
        return
    if args.manager == 'permissions':
        dist = repo / 'map/dist'
        if not (dist / 'index.html').is_file():
            raise FileNotFoundError('Build the frontend before applying Caddy permissions')
        for parent in reversed(dist.resolve().parents):
            subprocess.run(['sudo', 'setfacl', '-m', 'u:caddy:--x', str(parent)], check=True)
        subprocess.run(['sudo', 'setfacl', '-R', '-m', 'u:caddy:r-X', str(dist)], check=True)
        return
    prefix = Path(os.environ['CITY_ENV_PREFIX'])
    base = Path(os.environ['CITY_CONDA_BASE'])
    user = os.environ['CITY_USER']
    domain = os.environ.get('CITY_DOMAIN', '')
    if args.manager == 'systemd' and (not domain or any(c in domain for c in '\r\n\t /{}')):
        parser.error('set CITY_DOMAIN to your HTTPS domain before generating systemd configuration')
    backend_env = dotenv_values(repo / 'map_back/.env', encoding='utf-8-sig')
    storage = Path(os.environ.get('MAP_STORAGE_DIR') or backend_env.get('MAP_STORAGE_DIR') or repo / 'map_back/storage')
    if not storage.is_absolute():
        storage = repo / 'map_back' / storage
    tile_config = Path(os.environ.get('CITY_TILE_CONFIG', storage / 'tile-service.json'))
    tile_data = os.environ.get('CITY_TILE_DATA', str(home / '.local/share/city-tile'))
    settings = dict(CITY_REPO=str(repo), CITY_USER=user, CITY_USER_HOME=str(home),
        CITY_CONDA_BASE=str(base), CITY_ENV_PREFIX=str(prefix), CITY_TILE_DATA=tile_data,
        CITY_DEPLOY_DIR=str(out), CITY_TILE_CONFIG=str(tile_config), CITY_MANAGER=args.manager)
    if domain:
        settings['CITY_DOMAIN'] = domain
    # Explicit shell overrides are saved for both migrations and service processes.
    overrides = {key: os.environ[key] for key in ('MAP_STORAGE_DIR', 'MAP_DATABASE_URL') if key in os.environ}
    settings.update(overrides)
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    write(out / 'deploy.env', ''.join(f'export {key}={shlex.quote(value)}\n' for key, value in settings.items()), args.replace)
    tile_config.parent.mkdir(parents=True, exist_ok=True)
    if not tile_config.exists():
        write(tile_config, json.dumps(dict(url='http://127.0.0.1:18744', backend='http://127.0.0.1:8000', token=secrets.token_hex(32)), indent=2) + '\n')
    config = json.loads(tile_config.read_text(encoding='utf-8-sig'))
    if config.get('url') != 'http://127.0.0.1:18744' or config.get('backend') != 'http://127.0.0.1:8000' or len(config.get('token', '')) < 24:
        raise ValueError(f'check url, backend and token in {tile_config}; existing configuration was preserved')
    Path(tile_data).mkdir(parents=True, exist_ok=True)
    common = dict(HOME=str(home), PYTHONUNBUFFERED='1', CITY_TILE_CONFIG=str(tile_config),
        CITY_TILE_DATA=tile_data, CITY_TILE_TIPPECANOE=str(prefix / 'bin/tippecanoe'),
        CITY_TILE_HOST='127.0.0.1', CITY_TILE_PORT='18744',
        PYTHONPATH=f'{repo / "map_back"}:{repo}', **overrides)
    programs = [
        ('city-tile', repo, [prefix / 'bin/python', '-m', 'tile_service.launcher'], 10),
        ('city-oem', repo / 'oem_service', [repo / 'oem_service/.venv/bin/python', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '18745', '--workers', '1'], 15),
        ('city-building', repo, [repo / 'building_service/.venv/bin/python', '-m', 'uvicorn', 'building_service.api:app', '--host', '127.0.0.1', '--port', '18746', '--workers', '1'], 16),
        ('city-backend', repo / 'map_back', [prefix / 'bin/python', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000', '--workers', '1'], 20),
    ]
    if args.manager == 'systemd':
        for name, directory, command, _ in programs:
            after = 'network.target' + (' city-tile.service city-oem.service city-building.service' if name == 'city-backend' else '')
            env = {'PYTHONPATH': ''} if name in ('city-oem', 'city-building') else common
            # Conda's runtime environment is needed by the shared backend/tile environment.
            if name not in ('city-oem', 'city-building'):
                command = [base / 'bin/conda', 'run', '--no-capture-output', '--prefix', prefix, *command]
            text = f'[Unit]\nDescription={name}\nAfter={after}\n\n[Service]\nType=simple\nUser={user}\n'
            text += f'WorkingDirectory={str(directory).replace("%", "%%")}\n'
            text += ''.join('Environment=' + systemd_quote(f'{key}={value}') + '\n' for key, value in env.items())
            text += 'ExecStart=' + ' '.join(systemd_quote(str(arg).replace('$', '$$')) for arg in command) + '\n'
            text += 'Restart=on-failure\nRestartSec=5\nTimeoutStopSec=120\nKillMode=control-group\nUMask=0077\n\n[Install]\nWantedBy=multi-user.target\n'
            write(out / f'{name}.service', text, args.replace)
        write(out / 'city-static.conf', '[Unit]\nAfter=city-backend.service\n\n[Service]\nProtectHome=read-only\n', args.replace)
    else:
        logs = out / 'logs'
        logs.mkdir(exist_ok=True)
        common['PATH'] = f'{prefix / "bin"}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
        literal = lambda value: str(value).replace('%', '%%')
        text = f'''[unix_http_server]
file={literal(out / 'supervisor.sock')}
chmod=0600

[supervisord]
logfile={literal(logs / 'supervisord.log')}
logfile_maxbytes=10MB
logfile_backups=3
pidfile={literal(out / 'supervisord.pid')}
childlogdir={literal(logs)}
umask=0077
environment=''' + ','.join(f'{key}={literal(json.dumps(value))}' for key, value in common.items()) + f'''

[rpcinterface:supervisor]
supervisor.rpcinterface_factory=supervisor.rpcinterface:make_main_rpcinterface

[supervisorctl]
serverurl=unix://{literal(out / 'supervisor.sock')}
'''
        programs.append(('city-web', repo, ['/usr/bin/caddy', 'run', '--config', str(out / 'Caddyfile'), '--adapter', 'caddyfile'], 30))
        for name, directory, command, priority in programs:
            text += f'''
[program:{name}]
command={literal(shlex.join([str(arg) for arg in command]))}
directory={literal(directory)}
priority={priority}
autostart=false
autorestart=true
startsecs=3
startretries=3
stopasgroup=true
killasgroup=true
stopwaitsecs={30 if name == 'city-building' else 120}
redirect_stderr=true
stdout_logfile={literal(logs / (name + '.log'))}
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=3
'''
            if name in ('city-oem', 'city-building'):
                text += 'environment=PYTHONPATH=""\n'
        write(out / 'supervisord.conf', text, args.replace)
    caddy = '''SITE {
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
'''.replace('SITE', domain if args.manager == 'systemd' else ':80').replace('ROOT', json.dumps(str(repo / 'map/dist'), ensure_ascii=False))
    write(out / 'Caddyfile', caddy, args.replace)


if __name__ == '__main__':
    main()
