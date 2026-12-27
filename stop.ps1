$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Stop-ProcessGracefully([int]$targetPid) {
    $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if (-not $proc) { return }
    # Try graceful close first so uvicorn runs FastAPI lifespan shutdown (checkpoint_sqlite_wal()).
    taskkill /PID $targetPid 2>$null | Out-Null
    $proc.CloseMainWindow() | Out-Null
    if (-not $proc.WaitForExit(3000)) {
        Stop-Process -Id $targetPid -Force
    }
}

foreach ($pidFile in @(".fetcher.pid", ".backend.pid", ".frontend.pid")) {
    $path = Join-Path $root $pidFile
    if (Test-Path $path) {
        $procId = Get-Content $path -Raw
        if ($procId -match '^\d+$') {
            Stop-ProcessGracefully -targetPid ([int]$procId)
        }
        Remove-Item $path -Force
    }
}

foreach ($port in @(8090, 8000, 5173)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen
    foreach ($c in $conns) {
        Stop-ProcessGracefully -targetPid ([int]$c.OwningProcess)
    }
}
Write-Host "Stopped RoleSignal servers on ports 8090, 8000, and 5173." -ForegroundColor Green
