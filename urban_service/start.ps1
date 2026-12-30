param([switch]$Stop, [string]$BindHost = '127.0.0.1', [int]$Port = 18747)
$ErrorActionPreference = 'Stop'
$serviceRoot = $PSScriptRoot
$repoRoot = Split-Path -Parent $serviceRoot
$serviceStorage = Join-Path $serviceRoot 'storage'
$pidFile = Join-Path $serviceStorage 'service.pid'
$pythonPath = Join-Path $serviceRoot '.venv\Scripts\python.exe'

function Read-ServiceState {
    $raw = (Get-Content -LiteralPath $pidFile -Raw -Encoding UTF8).Trim()
    if ($raw -match '^\d+$') { return @{ pid = [int]$raw; legacy = $true; host = $BindHost; port = $Port } }
    return $raw | ConvertFrom-Json
}

function Assert-ServiceIdentity($process, $state) {
    $entry = '(^|\s)urban_service\.api:app(?=\s|$)'
    $portArgument = '(^|\s)--port(?:\s+|=)' + [regex]::Escape([string]$state.port) + '(?=\s|$)'
    $hostArgument = '(^|\s)--host(?:\s+|=)' + [regex]::Escape([string]$state.host) + '(?=\s|$)'
    $owned = $process.ExecutablePath -and ([IO.Path]::GetFullPath($process.ExecutablePath) -eq $pythonPath) -and
        ($process.CommandLine -match $entry) -and ($process.CommandLine -match $portArgument) -and ($process.CommandLine -match $hostArgument)
    if (-not $state.legacy) {
        $created = $state.created
        if ($created -is [datetime]) { $created = $created.ToUniversalTime().ToString('o') }
        $owned = $owned -and $created -and $process.CreationDate -and
            ($created -eq $process.CreationDate.ToUniversalTime().ToString('o')) -and
            ($state.executable -eq $process.ExecutablePath) -and ($state.root -eq $repoRoot)
    }
    if (-not $owned) { throw 'PID 记录与当前城市区域表征 worker 实例不匹配，未操作该进程。请检查 urban_service/storage/service.pid。' }
}

if (Test-Path -LiteralPath $pidFile) {
    $state = Read-ServiceState
    if (-not $state.pid -or [int]$state.pid -le 0) { throw 'worker PID 记录无效，请检查 urban_service/storage/service.pid。' }
    $existingProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($state.pid)"
    if ($existingProcess) {
        Assert-ServiceIdentity $existingProcess $state
        if ($Stop) {
            Stop-Process -Id $state.pid
            Wait-Process -Id $state.pid -Timeout 10 -ErrorAction SilentlyContinue
            if (Get-Process -Id $state.pid -ErrorAction SilentlyContinue) { throw 'worker 进程尚未停止，保留 PID 记录。' }
            Remove-Item -LiteralPath $pidFile
            Write-Output '城市区域表征 worker 已停止'
        } else { Write-Output '城市区域表征 worker 已经启动' }
        return
    }
    Remove-Item -LiteralPath $pidFile
}
if ($Stop) {
    Write-Output '城市区域表征 worker 已经停止'
    return
}
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '请先在项目根目录运行 uv sync --project urban_service --locked，再启动 worker。' }
New-Item -ItemType Directory -Force -Path $serviceStorage | Out-Null
$arguments = @('-m','uvicorn','urban_service.api:app','--host',$BindHost,'--port',"$Port",'--workers','1')
$serviceProcess = Start-Process -FilePath $pythonPath -ArgumentList $arguments -WorkingDirectory $repoRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $serviceStorage 'stdout.log') -RedirectStandardError (Join-Path $serviceStorage 'stderr.log')
Start-Sleep -Milliseconds 800
$process = Get-CimInstance Win32_Process -Filter "ProcessId=$($serviceProcess.Id)"
if (-not $process) { throw "worker 进程已退出，请检查 urban_service/storage/stderr.log。" }
$state = @{ pid = $serviceProcess.Id; created = $process.CreationDate.ToUniversalTime().ToString('o');
    executable = $process.ExecutablePath; root = $repoRoot; host = $BindHost; port = $Port }
Assert-ServiceIdentity $process $state
$state | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8
Write-Output "城市区域表征 worker 已启动：http://${BindHost}:$Port/health"
