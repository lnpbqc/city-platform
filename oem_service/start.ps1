param([switch]$Stop, [string]$BindHost = '127.0.0.1', [int]$Port = 18745)
$ErrorActionPreference = 'Stop'
$serviceRoot = $PSScriptRoot
$serviceStorage = Join-Path $serviceRoot 'storage'
$pidFile = Join-Path $serviceStorage 'service.pid'
$pythonPath = Join-Path $serviceRoot '.venv\Scripts\python.exe'

function Read-ServiceState {
    $raw = (Get-Content -LiteralPath $pidFile -Raw -Encoding UTF8).Trim()
    if ($raw -match '^\d+$') { return @{ pid = [int]$raw; legacy = $true; host = $BindHost; port = $Port } }
    return $raw | ConvertFrom-Json
}

function Assert-ServiceIdentity($process, $state) {
    $entry = '(^|\s)app\.main:app(?=\s|$)'
    $portArgument = '(^|\s)--port(?:\s+|=)' + [regex]::Escape([string]$state.port) + '(?=\s|$)'
    $hostArgument = '(^|\s)--host(?:\s+|=)' + [regex]::Escape([string]$state.host) + '(?=\s|$)'
    $owned = $process.ExecutablePath -and ([IO.Path]::GetFullPath($process.ExecutablePath) -eq $pythonPath) -and
        ($process.CommandLine -match $entry) -and ($process.CommandLine -match $portArgument) -and ($process.CommandLine -match $hostArgument)
    if (-not $state.legacy) {
        $created = $state.created
        if ($created -is [datetime]) { $created = $created.ToUniversalTime().ToString('o') }
        $owned = $owned -and $created -and $process.CreationDate -and
            ($created -eq $process.CreationDate.ToUniversalTime().ToString('o')) -and
            ($state.executable -eq $process.ExecutablePath) -and ($state.root -eq $serviceRoot)
    }
    if (-not $owned) { throw 'PID 记录与当前 OEM 实例不匹配，未操作该进程。请检查 storage/service.pid。' }
}

if (Test-Path -LiteralPath $pidFile) {
    $state = Read-ServiceState
    if (-not $state.pid -or [int]$state.pid -le 0) { throw 'OEM PID 记录无效，请检查 storage/service.pid。' }
    $existingProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($state.pid)"
    if ($existingProcess) {
        Assert-ServiceIdentity $existingProcess $state
        if ($Stop) {
            Stop-Process -Id $state.pid
            Wait-Process -Id $state.pid -Timeout 10 -ErrorAction SilentlyContinue
            if (Get-Process -Id $state.pid -ErrorAction SilentlyContinue) { throw 'OEM 进程尚未停止，保留 PID 记录。' }
            Remove-Item -LiteralPath $pidFile
        } else { Write-Output 'OEM 服务已经启动' }
        return
    }
    Remove-Item -LiteralPath $pidFile
}
if ($Stop) {
    Write-Output 'OEM 服务已经停止' 
    return
}
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '请先在 oem_service 目录运行 uv sync' }
New-Item -ItemType Directory -Force -Path $serviceStorage | Out-Null
$serviceProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-m','uvicorn','app.main:app','--host',$BindHost,'--port',"$Port") -WorkingDirectory $serviceRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $serviceStorage 'stdout.log') -RedirectStandardError (Join-Path $serviceStorage 'stderr.log')
$process = Get-CimInstance Win32_Process -Filter "ProcessId=$($serviceProcess.Id)"
if (-not $process) { throw 'OEM 进程已退出，请检查 storage/stderr.log。' }
$state = @{ pid = $serviceProcess.Id; created = $process.CreationDate.ToUniversalTime().ToString('o');
    executable = $process.ExecutablePath; root = $serviceRoot; host = $BindHost; port = $Port }
Assert-ServiceIdentity $process $state
$state | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8
Write-Output "OEM 服务已启动：http://${BindHost}:$Port/health"
