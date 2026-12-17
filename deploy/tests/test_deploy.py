import base64
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


DEPLOY = Path(__file__).resolve().parents[1]
git = shutil.which('git')
BASH = shutil.which('bash') if os.name != 'nt' else str(Path(git).resolve().parents[1] / 'bin/bash.exe') if git else None
POWERSHELL = shutil.which('powershell.exe')


class ConfigureTests(unittest.TestCase):
    def load_module(self):
        spec = importlib.util.spec_from_file_location('city_configure', DEPLOY / 'configure.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_configuration_preserves_existing_data_and_quotes_paths(self):
        for manager in ('systemd', 'supervisor'):
            with self.subTest(manager=manager), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / 'city space % test'
                storage = root / 'map_back/storage'
                storage.mkdir(parents=True)
                config = storage / 'tile-service.json'
                original = {'url': 'http://127.0.0.1:18744', 'backend': 'http://127.0.0.1:8000', 'token': 'a' * 64}
                config.write_text(json.dumps(original))
                (root / 'map_back/.env').write_text('OEM_SERVICE_TOKEN=keep-me\n')
                out = root / 'deployment'
                env = {**os.environ, 'CITY_REPO': str(root), 'CITY_DEPLOY_DIR': str(out),
                       'CITY_ENV_PREFIX': str(root / 'env'), 'CITY_CONDA_BASE': str(root / 'conda'),
                       'CITY_USER': 'tester', 'CITY_USER_HOME': str(root / 'home'),
                       'CITY_DOMAIN': 'maps.example.org'}
                for name in ('MAP_STORAGE_DIR', 'MAP_DATABASE_URL', 'CITY_TILE_CONFIG'):
                    env.pop(name, None)
                command = [sys.executable, str(DEPLOY / 'configure.py'), manager]
                first = subprocess.run(command, env=env, capture_output=True, text=True)
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(json.loads(config.read_text()), original)
                self.assertEqual((root / 'map_back/.env').read_text(), 'OEM_SERVICE_TOKEN=keep-me\n')
                self.assertIn('CITY_MANAGER=' + manager, (out / 'deploy.env').read_text())
                caddy = out / 'Caddyfile'
                self.assertIn('max_size 11GiB', caddy.read_text())
                self.assertIn('handle @backend', caddy.read_text())
                self.assertIn('maps.example.org' if manager == 'systemd' else ':80', caddy.read_text())
                if manager == 'systemd':
                    backend = (out / 'city-backend.service').read_text()
                    self.assertIn('After=network.target city-tile.service city-oem.service city-building.service', backend)
                    building = (out / 'city-building.service').read_text()
                    self.assertNotIn('conda', building.split('ExecStart=')[1])
                    self.assertIn('%%', backend)
                    self.assertNotIn('Environment="MAP_STORAGE_DIR=', backend)
                    self.assertIn('After=city-backend.service', (out / 'city-static.conf').read_text())
                else:
                    conf = (out / 'supervisord.conf').read_text()
                    self.assertIn('[program:city-web]', conf)
                    self.assertIn('autostart=false', conf)
                    self.assertIn('%%', conf)
                    building = conf.split('[program:city-building]')[1].split('[program:')[0]
                    self.assertIn('stopwaitsecs=30\n', building)
                    self.assertEqual(conf.count('stopwaitsecs=120\n'), 4)
                self.assertIn('building_service.api:app', building)
                self.assertIn('18746', building)
                self.assertIn('building_service', building)
                self.assertIn('.venv', building)
                caddy.write_text('existing website\n')
                second = subprocess.run(command, env=env, capture_output=True, text=True)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertEqual(caddy.read_text(), 'existing website\n')

    def test_custom_storage_and_backup_include_external_database(self):
        module = self.load_module()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'repo'
            backend = repo / 'map_back'
            backend.mkdir(parents=True)
            storage = Path(tmp) / 'data'
            storage.mkdir()
            (storage / 'asset.bin').write_bytes(b'asset')
            database = Path(tmp) / 'external.db'
            database.write_bytes(b'database')
            Path(str(database) + '-wal').write_bytes(b'wal')
            (backend / '.env').write_text(f'MAP_STORAGE_DIR={storage.as_posix()}\nMAP_DATABASE_URL=sqlite:///{database.as_posix()}\n')
            building = repo / 'building_service'
            (building / 'custom').mkdir(parents=True)
            (building / '.env').write_text('BUILDING_STORAGE=custom\n')
            (building / 'custom/job.json').write_text('{}')
            home = Path(tmp) / 'home'
            revision = subprocess.CompletedProcess([], 0, stdout='abc123\n')
            env = {key: value for key, value in os.environ.items() if key not in ('MAP_STORAGE_DIR', 'MAP_DATABASE_URL', 'BUILDING_STORAGE')}
            with patch.dict(os.environ, env, clear=True), patch.object(Path, 'home', return_value=home), patch.object(module.subprocess, 'run', return_value=revision), redirect_stdout(io.StringIO()):
                module.backup(repo, Path(tmp) / 'deployment')
            result = next((home / 'city-backups').iterdir())
            self.assertEqual((result / 'storage/asset.bin').read_bytes(), b'asset')
            self.assertEqual((result / 'database.db-wal').read_bytes(), b'wal')
            self.assertEqual((result / 'building-storage/job.json').read_text(), '{}')
            self.assertEqual((result / 'building.env').read_bytes(), (building / '.env').read_bytes())
            self.assertEqual(json.loads((result / 'manifest.json').read_text())['building-storage'], str((building / 'custom').resolve()))
            self.assertEqual((result / 'database.db').read_bytes(), b'database')
            self.assertEqual(json.loads((result / 'manifest.json').read_text())['database.db'], str(database.resolve()))

    def test_generation_uses_custom_storage_without_overriding_runtime_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'map_back').mkdir()
            storage = repo / 'custom data'
            (repo / 'map_back/.env').write_text(f'MAP_STORAGE_DIR={storage.as_posix()}\n')
            env = {**os.environ, 'CITY_REPO': str(repo), 'CITY_DEPLOY_DIR': str(repo / 'config'),
                'CITY_ENV_PREFIX': str(repo / 'env'), 'CITY_CONDA_BASE': str(repo / 'conda'),
                'CITY_USER': 'test', 'CITY_USER_HOME': str(repo / 'home')}
            env.pop('MAP_STORAGE_DIR', None)
            env.pop('MAP_DATABASE_URL', None)
            env.pop('CITY_TILE_CONFIG', None)
            result = subprocess.run([sys.executable, str(DEPLOY / 'configure.py'), 'supervisor'], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((storage / 'tile-service.json').exists())
            self.assertNotIn('MAP_STORAGE_DIR=', (repo / 'config/supervisord.conf').read_text())


@unittest.skipUnless(BASH and Path(BASH).exists(), 'Bash unavailable')
class LinuxTests(unittest.TestCase):
    def run_action(self, action, manager='systemd', services=(), fail='', state='STOPPED', failure_code=1):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'deploy.env').write_text('export CITY_MANAGER=' + manager + '\nexport CITY_DEPLOY_DIR=' + repr(root.as_posix()) + '\n')
            mock = root / 'mock'
            mock.mkdir()
            for name in ('sudo', 'systemctl', 'supervisorctl', 'supervisord', 'timeout'):
                script = mock / name
                script.write_text('#!/usr/bin/env bash\n'
                    'if [[ "${0##*/}" == sudo ]]; then exec "$@"; fi\n'
                    'if [[ "${0##*/}" == timeout ]]; then shift 2; exec "$@"; fi\n'
                    'echo "${0##*/} $*" >> "$TEST_LOG"\n'
                    'if [[ "${0##*/}" == supervisorctl && "$*" == *" status "* ]]; then echo "${@: -1} $TEST_STATE details"; [[ "$TEST_STATE" == RUNNING ]]; exit; fi\n'
                    'if [[ -n "$TEST_FAIL" && "$*" == *"$TEST_FAIL"* ]]; then exit "$TEST_FAILURE_CODE"; fi\n')
                script.chmod(0o755)
            log = root / 'calls'
            command = 'if command -v cygpath >/dev/null; then TEST_BIN="$(cygpath -u "$TEST_BIN")"; fi; export PATH="$TEST_BIN:$PATH"; bash "$TEST_SCRIPT" "$@"'
            result = subprocess.run([BASH, '-c', command, 'test', action, *services], env={**os.environ,
                'CITY_DEPLOY_ENV': str(root / 'deploy.env'), 'TEST_BIN': mock.as_posix(),
                'TEST_SCRIPT': (DEPLOY / 'city.sh').as_posix(), 'TEST_LOG': log.as_posix(),
                'TEST_FAIL': fail, 'TEST_STATE': state, 'TEST_FAILURE_CODE': str(failure_code)},
                capture_output=True, text=True, timeout=10)
            return result, log.read_text().splitlines() if log.exists() else []

    def test_systemd_restart_stops_everything_before_starting(self):
        result, calls = self.run_action('restart')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['systemctl stop caddy', 'systemctl stop city-backend',
            'systemctl stop city-building', 'systemctl stop city-oem', 'systemctl stop city-tile', 'systemctl start city-tile',
            'systemctl start city-oem', 'systemctl start city-building', 'systemctl start city-backend', 'systemctl start caddy'])

    def test_supervisor_single_component_and_failure(self):
        result, calls = self.run_action('start', 'supervisor', ('backend',))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[-1].endswith('start city-backend'))
        result, calls = self.run_action('start', fail='start city-oem')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any('city-backend' in call for call in calls))

    def test_building_only(self):
        result, calls = self.run_action('restart', services=('building',))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['systemctl stop city-building', 'systemctl start city-building'])
        result, calls = self.run_action('start', 'supervisor', ('building',))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[-1].endswith('start city-building'))

    def test_supervisor_stop_timeout_reports_progress_and_skips_restart(self):
        result, calls = self.run_action('restart', 'supervisor', ('building',), fail='stop city-building',
                                        state='RUNNING', failure_code=124)
        self.assertEqual(result.returncode, 124)
        self.assertIn('stop city-building', result.stderr)
        self.assertIn('timed out', result.stderr)
        self.assertTrue(calls[-1].endswith('stop city-building'))
        self.assertFalse(any(' start ' in call for call in calls))

    def test_invalid_component_is_rejected_before_any_call(self):
        result, calls = self.run_action('stop', services=('unrelated',))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])

    def test_supervisor_repeated_start_and_stop_do_not_issue_mutations(self):
        for action, state in [('start', 'RUNNING'), ('stop', 'STOPPED')]:
            result, calls = self.run_action(action, 'supervisor', state=state)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(calls), 5)
            self.assertTrue(all(' status city-' in call for call in calls))


@unittest.skipUnless(POWERSHELL, 'Windows PowerShell unavailable')
class WindowsTests(unittest.TestCase):
    def run_ps(self, code):
        encoded = base64.b64encode(code.encode('utf-16-le')).decode()
        result = subprocess.run([POWERSHELL, '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        return json.loads(result.stdout.decode('utf-8-sig'))

    def test_backend_lifecycle_is_idempotent_and_refuses_foreign_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'deploy').mkdir()
            (repo / 'map_back/.venv/Scripts').mkdir(parents=True)
            (repo / 'map_back/.venv/Scripts/python.exe').touch()
            shutil.copyfile(DEPLOY / 'city.ps1', repo / 'deploy/city.ps1')
            state = self.run_ps(". '" + str(repo / 'deploy/city.ps1') + "'\n" + r'''
$global:fake=$null; $global:starts=0; $global:stops=0
function Get-CimInstance { param($ClassName,$Filter) return $global:fake }
function Start-Process {
    param($FilePath,$ArgumentList,$WorkingDirectory,$WindowStyle,[switch]$PassThru,$RedirectStandardOutput,$RedirectStandardError)
    $global:starts++
    $global:fake=[pscustomobject]@{ProcessId=4242; ExecutablePath=$FilePath; CommandLine="$FilePath $ArgumentList"; CreationDate=[datetime]'2026-11-29T00:00:00Z'}
    return [pscustomobject]@{Id=4242}
}
function Stop-Process { param($Id) $global:stops++; $global:fake=$null }
function Wait-Process { param($Id,$Timeout,$ErrorAction) }
function Get-Process { param($Id,$ErrorAction) return $global:fake }
Invoke-City start @('backend') | Out-Null
Invoke-City start @('backend') | Out-Null
$global:fake.CommandLine='foreign application'
$rejected=$false
try { Invoke-City stop @('backend') | Out-Null } catch { $rejected=$true }
$stopsBefore=$global:stops
$global:fake.CommandLine="$($global:fake.ExecutablePath) -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1"
Invoke-City stop @('backend') | Out-Null
Invoke-City stop @('backend') | Out-Null
@{starts=$global:starts; stops=$global:stops; stopsBefore=$stopsBefore; rejected=$rejected; record=(Test-Path (Join-Path $stateDir 'backend.json'))} | ConvertTo-Json -Compress
''')
            self.assertEqual(state, {'starts': 1, 'stops': 1, 'stopsBefore': 0, 'rejected': True, 'record': False})

    def test_storage_is_read_from_backend_dotenv_without_importing_application(self):
        state = self.run_ps(". '" + str(DEPLOY / 'city.ps1') + "'\n" + r'''
$env:MAP_STORAGE_DIR=$null
$storage=Get-CityStorage
$env:MAP_STORAGE_DIR='relative-data'
@{storage=$storage; relative=(Get-CityStorage); expected=(Join-Path $repo 'map_back/relative-data')} | ConvertTo-Json -Compress
''')
        self.assertTrue(Path(state['storage']).is_absolute())
        self.assertEqual(Path(state['relative']), Path(state['expected']))

    def test_restart_order_and_fail_fast(self):
        state = self.run_ps(". '" + str(DEPLOY / 'city.ps1') + "'\n" + r'''
$global:calls = @()
function Invoke-CityComponent($Action, $Name) { $global:calls += "$Action $Name" }
Invoke-City restart
$restart = @($global:calls)
$global:calls = @()
function Invoke-CityComponent($Action, $Name) {
    $global:calls += "$Action $Name"
    if ($Name -eq 'oem') { throw 'failed' }
}
$failed = $false
try { Invoke-City start } catch { $failed = $true }
@{restart=$restart; calls=@($global:calls); failed=$failed} | ConvertTo-Json -Compress
''')
        self.assertEqual(state['restart'], ['stop web', 'stop backend', 'stop building', 'stop oem', 'stop tile',
            'start tile', 'start oem', 'start building', 'start backend', 'start web'])
        self.assertEqual(state['calls'], ['start tile', 'start oem'])
        self.assertTrue(state['failed'])

    def test_identity_rejects_reused_pid_and_foreign_command(self):
        state = self.run_ps(". '" + str(DEPLOY / 'city.ps1') + "'\n" + r'''
$created = [datetime]'2026-11-29T00:00:00Z'
$record = @{root=$repo; executable='D:\python.exe'; command='-m uvicorn app.main:app'; created=$created.ToUniversalTime().ToString('o')}
$process = [pscustomobject]@{ExecutablePath=$record.executable; CommandLine='D:\python.exe -m uvicorn app.main:app'; CreationDate=$created}
$valid = $false
try { Assert-CityIdentity $process $record; $valid=$true } catch {}
$record.created=$created.ToUniversalTime()
Assert-CityIdentity $process $record
$process.CreationDate=$created.AddSeconds(1)
$reused=$false
try { Assert-CityIdentity $process $record } catch { $reused=$true }
$process.CreationDate=$created; $process.CommandLine='other application'
$foreign=$false
try { Assert-CityIdentity $process $record } catch { $foreign=$true }
@{valid=$valid; reused=$reused; foreign=$foreign} | ConvertTo-Json -Compress
''')
        self.assertEqual(state, {'valid': True, 'reused': True, 'foreign': True})


if __name__ == '__main__':
    unittest.main()
