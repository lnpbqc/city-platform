param(
    [ValidateSet('start','stop','restart','status','logs')][string]$Action = 'status',
    [ValidateSet('tile','oem','building','backend','web')][string[]]$Service = @('tile','oem','building','backend','web')
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$stateDir = Join-Path $repo '.city-run'

function Assert-CityIdentity($Process, $Record) {
    # PowerShell 7 parses ISO timestamps as DateTime. Windows PowerShell keeps the string.
    $created = $Record.created
    if ($created -is [datetime]) { $created = $created.ToUniversalTime().ToString('o') }
    if ($Record.root -ne $repo -or -not $Process.ExecutablePath -or
        $Process.ExecutablePath -ne $Record.executable -or -not $Process.CreationDate -or
        $Process.CreationDate.ToUniversalTime().ToString('o') -ne $created -or
        -not $Process.CommandLine.Contains($Record.command)) {
        throw 'Process identity does not match this city instance; no process was stopped.'
    }
}

function Get-CityProcess($Name) {
    $path = Join-Path $stateDir "$Name.json"
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $record = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $record.pid -or [int]$record.pid -le 0) { throw "Invalid process record: $path" }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($record.pid)"
    if ($process) { Assert-CityIdentity $process $record }
    return $process
}

function Get-CityStorage {
    $backend = Join-Path $repo 'map_back'
    if ($env:MAP_STORAGE_DIR) {
        $value = if ([IO.Path]::IsPathRooted($env:MAP_STORAGE_DIR)) { $env:MAP_STORAGE_DIR } else { Join-Path $backend $env:MAP_STORAGE_DIR }
        return [IO.Path]::GetFullPath($value)
    }
    $python = Join-Path $backend '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Run uv sync --locked --no-dev in map_back first.' }
    $code = 'import sys; from pathlib import Path; from dotenv import dotenv_values; root=Path(sys.argv[1]); value=Path(dotenv_values(root/".env", encoding="utf-8-sig").get("MAP_STORAGE_DIR") or root/"storage"); print(value if value.is_absolute() else root/value)'
    $value = $code | & $python - $backend
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read backend storage configuration.' }
    return ($value -join '').Trim()
}

function Invoke-CityComponent($Operation, $Name) {
    if ($Name -in @('tile','oem') -and $Operation -in @('start','stop')) {
        $script = Join-Path $repo "${Name}_service/start.ps1"
        $originalStorage = $env:MAP_STORAGE_DIR
        try {
            if ($Name -eq 'tile') { $env:MAP_STORAGE_DIR = Get-CityStorage }
            if ($Operation -eq 'stop') { & $script -Stop } else { & $script }
        } finally { $env:MAP_STORAGE_DIR = $originalStorage }
        return
    }
    if ($Operation -eq 'logs') {
        $paths = switch ($Name) {
            tile { $storage = Get-CityStorage; Join-Path $storage 'tile-service.stdout.log'; Join-Path $storage 'tile-service.stderr.log' }
            oem { Join-Path $repo 'oem_service/storage/stdout.log'; Join-Path $repo 'oem_service/storage/stderr.log' }
            default { Join-Path $stateDir "$Name.stdout.log"; Join-Path $stateDir "$Name.stderr.log" }
        }
        foreach ($path in $paths) {
            if (Test-Path -LiteralPath $path) { Write-Output "--- $path"; Get-Content -LiteralPath $path -Tail 80 }
            else { Write-Output "No log: $path" }
        }
        return
    }
    if ($Operation -eq 'status') {
        $url = switch ($Name) {
            tile { 'http://127.0.0.1:18744/health' }
            oem { 'http://127.0.0.1:18745/health' }
            building { 'http://127.0.0.1:18746/health' }
            backend { 'http://127.0.0.1:8000/api/health' }
            web { 'http://127.0.0.1:5173/' }
        }
        if ($Name -in @('web','backend','building')) { $null = Get-CityProcess $Name }
        if ($Name -eq 'web') { $null = Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 5 }
        else {
            $health = Invoke-RestMethod $url -TimeoutSec 5
            $healthy = if ($Name -in @('oem','building')) { $health.ready } else { $health.status -eq 'ok' }
            if (-not $healthy -or ($Name -eq 'tile' -and -not $health.worker_alive)) { throw "$Name is not ready" }
        }
        Write-Output "$Name OK $url"
        return
    }
    $process = Get-CityProcess $Name
    $path = Join-Path $stateDir "$Name.json"
    if ($Operation -eq 'stop') {
        if ($process) {
            Stop-Process -Id $process.ProcessId
            Wait-Process -Id $process.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
            if (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) { throw "$Name has not stopped; record retained" }
        }
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        Write-Output "$Name stopped"
        return
    }
    if ($process) { Write-Output "$Name already running"; return }
    if ($Name -eq 'building') {
        $working = $repo
        $executable = Join-Path $repo 'building_service/.venv/Scripts/python.exe'
        $arguments = '-m uvicorn building_service.api:app --host 127.0.0.1 --port 18746 --workers 1'
    } elseif ($Name -eq 'backend') {
        $working = Join-Path $repo 'map_back'
        $executable = Join-Path $working '.venv/Scripts/python.exe'
        $arguments = '-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1'
    } else {
        $working = Join-Path $repo map
        $executable = (Get-Command node.exe -ErrorAction Stop).Source
        $vite = Join-Path $working 'node_modules/vite/bin/vite.js'
        if (-not (Test-Path -LiteralPath $vite)) { throw 'Run pnpm install --frozen-lockfile in map first.' }
        $arguments = '"' + $vite + '" --host 127.0.0.1 --port 5173 --strictPort'
    }
    if (-not (Test-Path -LiteralPath $executable)) { throw "Missing runtime: $executable" }
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    $started = Start-Process -FilePath $executable -ArgumentList $arguments -WorkingDirectory $working -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $stateDir "$Name.stdout.log") -RedirectStandardError (Join-Path $stateDir "$Name.stderr.log")
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($started.Id)"
    if (-not $process) { throw "$Name exited; check $stateDir/$Name.stderr.log" }
    $record = @{pid=$started.Id; root=$repo; executable=$executable; command=$arguments; created=$process.CreationDate.ToUniversalTime().ToString('o')}
    Assert-CityIdentity $process $record
    $record | ConvertTo-Json | Set-Content -LiteralPath $path -Encoding UTF8
    Write-Output "$Name started"
}

function Invoke-City([string]$Operation, [string[]]$Components = @('tile','oem','building','backend','web')) {
    foreach ($name in $Components) { if ($name -notin @('tile','oem','building','backend','web')) { throw "Unknown component: $name" } }
    $operations = if ($Operation -eq 'restart') { @('stop','start') } else { @($Operation) }
    $failed = $false
    foreach ($op in $operations) {
        $order = if ($op -eq 'stop') { @('web','backend','building','oem','tile') } else { @('tile','oem','building','backend','web') }
        foreach ($name in $order) {
            if ($name -notin $Components) { continue }
            try { Invoke-CityComponent $op $name }
            catch { if ($op -notin @('status','logs')) { throw }; Write-Warning "$name : $_"; $failed=$true }
        }
    }
    if ($failed) { throw 'Some components failed; see messages above.' }
}

if ($MyInvocation.InvocationName -ne '.') { Invoke-City $Action $Service }
