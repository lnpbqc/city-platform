import base64
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize('scenario', ['foreign-stop', 'foreign-start', 'reused-pid', 'own-stop', 'legacy-stop', 'stale-start'])
@pytest.mark.parametrize('shell', ['powershell.exe', 'pwsh.exe'])
def test_start_script_verifies_instance_identity(tmp_path, scenario, shell):
    executable = shutil.which(shell)
    if os.name != 'nt' or not executable:
        pytest.skip('Windows PowerShell required')
    root = tmp_path / 'service'
    (root / 'storage').mkdir(parents=True)
    (root / '.venv/Scripts').mkdir(parents=True)
    (root / '.venv/Scripts/python.exe').touch()
    shutil.copyfile(Path(__file__).resolve().parents[1] / 'start.ps1', root / 'start.ps1')
    command = r'''
$root = $env:OEM_TEST_ROOT
$scenario = $env:OEM_TEST_SCENARIO
$python = Join-Path $root '.venv\Scripts\python.exe'
$created = [datetime]'2026-11-28T01:00:00Z'
$global:stops = @(); $global:starts = 0
$global:fake = [pscustomobject]@{ProcessId=4242; ExecutablePath=$python; CreationDate=$created; CommandLine="$python -m uvicorn app.main:app --host 127.0.0.1 --port 18745"}
if ($scenario -like 'foreign-*') { $global:fake.ExecutablePath = 'D:\other-project\.venv\Scripts\python.exe' }
function Get-CimInstance { param($ClassName,$Filter) return $global:fake }
function Get-Process { param($Id,$ErrorAction) return $global:fake }
function Stop-Process { param($Id) $global:stops += $Id; $global:fake=$null }
function Wait-Process { param($Id,$Timeout,$ErrorAction) }
$global:template = $global:fake
function Start-Process { $global:starts++; $global:fake=$global:template; return [pscustomobject]@{Id=4242} }
$state = @{pid=4242; created=$created.ToUniversalTime().ToString('o'); executable=$python; root=$root; host='127.0.0.1'; port=18745}
if ($scenario -eq 'reused-pid') { $state.created = $created.AddDays(-1).ToUniversalTime().ToString('o') }
$pidPath = Join-Path $root 'storage/service.pid'
if ($scenario -like 'foreign-*' -or $scenario -eq 'legacy-stop' -or $scenario -eq 'stale-start') { '4242' | Set-Content -LiteralPath $pidPath }
else { $state | ConvertTo-Json | Set-Content -LiteralPath $pidPath }
if ($scenario -eq 'stale-start') { $global:fake = $null }
$rejected = $false
try {
    if ($scenario -like '*-start') { & (Join-Path $root 'start.ps1') | Out-Null }
    else { & (Join-Path $root 'start.ps1') -Stop | Out-Null }
} catch { $rejected = $true }
@{stops=@($global:stops); starts=$global:starts; rejected=$rejected; record_exists=(Test-Path -LiteralPath $pidPath)} | ConvertTo-Json -Compress
'''
    encoded = base64.b64encode(command.encode('utf-16-le')).decode('ascii')
    response = subprocess.run([executable, '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        env={**os.environ, 'OEM_TEST_ROOT': str(root), 'OEM_TEST_SCENARIO': scenario}, capture_output=True, timeout=20)
    assert response.returncode == 0, response.stderr
    state = json.loads(response.stdout.decode('utf-8-sig'))
    if scenario in ('own-stop', 'legacy-stop'):
        assert state['stops'] == [4242]
        assert not state['record_exists']
    elif scenario == 'stale-start':
        assert state['starts'] == 1
    else:
        assert state['stops'] == []
        assert state['starts'] == 0
        assert state['rejected'] is True
        assert state['record_exists'] is True
