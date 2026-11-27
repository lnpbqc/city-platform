param([switch]$Stop, [string]$BindHost = '127.0.0.1', [int]$Port = 18745)
$ErrorActionPreference = 'Stop'
$serviceRoot = $PSScriptRoot
$serviceStorage = Join-Path $serviceRoot 'storage'
$pidFile = Join-Path $serviceStorage 'service.pid'
if ($Stop) {
    if (Test-Path -LiteralPath $pidFile) {
        $serviceProcessId = [int](Get-Content -LiteralPath $pidFile)
        $serviceProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$serviceProcessId"
        if ($serviceProcess -and $serviceProcess.CommandLine -like '*app.main:app*' -and $serviceProcess.CommandLine -like "*--port $Port*") {
            Stop-Process -Id $serviceProcessId
        }
        Remove-Item -LiteralPath $pidFile
    }
    return
}
$pythonPath = Join-Path $serviceRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '请先在 oem_service 目录运行 uv sync' }
New-Item -ItemType Directory -Force -Path $serviceStorage | Out-Null
if (Test-Path -LiteralPath $pidFile) {
    $existingProcess = Get-Process -Id ([int](Get-Content -LiteralPath $pidFile)) -ErrorAction SilentlyContinue
    if ($existingProcess) { Write-Output 'OEM 服务已经启动'; return }
}
$serviceProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-m','uvicorn','app.main:app','--host',$BindHost,'--port',"$Port") -WorkingDirectory $serviceRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $serviceStorage 'stdout.log') -RedirectStandardError (Join-Path $serviceStorage 'stderr.log')
Set-Content -LiteralPath $pidFile -Value $serviceProcess.Id
Write-Output "OEM 服务已启动：http://${BindHost}:$Port/health"
