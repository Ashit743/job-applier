param(
    [switch]$KeepDocker
)

$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Stop-ProcessGracefully([int]$targetPid) {
    if ($targetPid -le 0) { return }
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
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        Stop-ProcessGracefully -targetPid ([int]$c.OwningProcess)
    }
}
Write-Host "Stopped RoleSignal servers on ports 8090, 8000, and 5173." -ForegroundColor Green

if (-not $KeepDocker) {
    $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
    if ($dockerCmd) {
        $null = & $dockerCmd.Source info --format '{{.ServerVersion}}' 2>$null
        if ($LASTEXITCODE -eq 0) {
            $runningIds = & $dockerCmd.Source ps -a --filter "name=rolesignal-redpanda" -q 2>$null
            if ($runningIds) {
                Write-Host "Stopping Redpanda + Console Docker containers (volumes kept)..." -ForegroundColor Cyan
                Push-Location $root
                try {
                    & $dockerCmd.Source compose --profile events down
                } finally {
                    Pop-Location
                }
            }
        } else {
            # Docker daemon is stopped (normal for default go_http mode).
            $global:LASTEXITCODE = 0
        }
    }
}
